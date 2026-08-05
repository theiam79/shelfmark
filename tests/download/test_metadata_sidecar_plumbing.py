"""Tests for metadata provenance plumbing and sidecar delivery integration."""

import json
from threading import Event
from types import SimpleNamespace

import pytest


class _AvailableSource:
    display_name = "Test Source"

    def is_available(self):
        return True


@pytest.fixture(autouse=True)
def source_available_by_default(monkeypatch):
    import shelfmark.download.orchestrator as orchestrator

    monkeypatch.setattr(orchestrator, "get_source", lambda _source: _AvailableSource())


def queue_and_capture(monkeypatch, release_data):
    """Run queue_release and return the DownloadTask that reached the queue."""
    import shelfmark.download.orchestrator as orchestrator

    captured = {}

    def fake_add(task):
        captured["task"] = task
        return True

    monkeypatch.setattr(orchestrator.config, "get", lambda key, default=None, user_id=None: default)
    monkeypatch.setattr(orchestrator.book_queue, "add", fake_add)
    monkeypatch.setattr(orchestrator, "ws_manager", None)

    success, error = orchestrator.queue_release(release_data)
    assert success, error
    return captured["task"]


# --- queue-time plumbing ----------------------------------------------------


def test_queue_release_carries_identifiers_onto_task(monkeypatch):
    task = queue_and_capture(
        monkeypatch,
        {
            "source": "prowlarr",
            "source_id": "abc",
            "title": "Mort",
            "isbn_13": "9780552131063",
            "asin": "B000W932VS",
            "metadata_provider": "hardcover",
            "metadata_provider_id": "379631",
            "publisher": "Corgi",
            "authors": ["Terry Pratchett"],
            "narrators": ["Nigel Planer"],
        },
    )

    assert task.identifiers["isbn_13"] == "9780552131063"
    assert task.identifiers["asin"] == "B000W932VS"
    assert task.metadata_provider == "hardcover"
    assert task.metadata_provider_id == "379631"
    assert task.publisher == "Corgi"
    assert task.authors == ["Terry Pratchett"]
    assert task.narrators == ["Nigel Planer"]


def test_queue_release_reads_identifiers_from_extra(monkeypatch):
    task = queue_and_capture(
        monkeypatch,
        {
            "source": "prowlarr",
            "source_id": "abc",
            "title": "Mort",
            "extra": {"identifiers": {"ISBN_13": "9780552131063"}, "genres": ["Fantasy"]},
        },
    )

    assert task.identifiers == {"isbn_13": "9780552131063"}
    assert task.genres == ["Fantasy"]


def test_queue_release_without_metadata_leaves_fields_empty(monkeypatch):
    """No provider data must mean no invented provenance."""
    task = queue_and_capture(
        monkeypatch,
        {"source": "prowlarr", "source_id": "abc", "title": "Mort"},
    )

    assert task.identifiers == {}
    assert task.metadata_provider is None
    assert task.metadata_provider_id is None
    assert task.authors == []


def test_blank_identifier_values_are_dropped(monkeypatch):
    task = queue_and_capture(
        monkeypatch,
        {
            "source": "prowlarr",
            "source_id": "abc",
            "title": "Mort",
            "isbn_13": "   ",
            "asin": "B000W932VS",
        },
    )

    assert task.identifiers == {"asin": "B000W932VS"}


# --- retry round-trip -------------------------------------------------------


def test_metadata_survives_retry_serialization(monkeypatch):
    import shelfmark.download.orchestrator as orchestrator

    task = queue_and_capture(
        monkeypatch,
        {
            "source": "prowlarr",
            "source_id": "abc",
            "title": "Mort",
            "isbn_13": "9780552131063",
            "metadata_provider": "hardcover",
            "metadata_provider_id": "379631",
            "authors": ["Terry Pratchett"],
            "description": "A novel.",
        },
    )

    payload = orchestrator.serialize_task_for_retry(task)
    # Must survive an actual JSON round-trip, since it is persisted as a column.
    restored = orchestrator._restore_task_from_retry_payload(json.loads(json.dumps(payload)))

    assert restored.identifiers == {"isbn_13": "9780552131063"}
    assert restored.metadata_provider == "hardcover"
    assert restored.metadata_provider_id == "379631"
    assert restored.authors == ["Terry Pratchett"]
    assert restored.description == "A novel."


# --- delivery integration ---------------------------------------------------


def run_folder_output(monkeypatch, tmp_path, *, config_values, sidecar_error=None):
    """Drive process_folder_output with the transfer pipeline stubbed out."""
    import shelfmark.core.config as core_config
    import shelfmark.download.outputs.folder as folder_output
    from shelfmark.core.models import DownloadTask
    from shelfmark.download.staging import STAGE_NONE

    destination = tmp_path / "library"
    item_dir = destination / "Terry Pratchett" / "Mort (1987)"
    item_dir.mkdir(parents=True)
    delivered = item_dir / "Mort.epub"
    delivered.write_text("book")

    temp_file = tmp_path / "staged.epub"
    temp_file.write_text("book")

    monkeypatch.setattr(
        core_config.config,
        "get",
        lambda key, default=None, **_kwargs: config_values.get(key, default),
    )

    plan = folder_output._ProcessingPlan(
        destination=destination,
        organization_mode="organize",
        use_hardlink=False,
        allow_archive_extraction=False,
        stage_action=STAGE_NONE,
        staging_dir=tmp_path / "staging",
        hardlink_source=None,
    )
    monkeypatch.setattr(folder_output, "_build_processing_plan", lambda *a, **k: plan)

    output_plan = SimpleNamespace(stage_action=STAGE_NONE, staging_dir=tmp_path / "staging")
    prepared = SimpleNamespace(
        output_plan=output_plan,
        working_path=temp_file,
        files=[temp_file],
        rejected_files=[],
        cleanup_paths=[],
    )

    pipeline = "shelfmark.download.postprocess.pipeline"
    monkeypatch.setattr(f"{pipeline}.prepare_output_files", lambda *a, **k: prepared)
    monkeypatch.setattr(
        f"{pipeline}.transfer_book_files",
        lambda *a, **k: ([delivered], None, {"move": 1}),
    )
    monkeypatch.setattr(f"{pipeline}.is_torrent_source", lambda *a, **k: False)
    monkeypatch.setattr(f"{pipeline}.maybe_run_custom_script", lambda *a, **k: True)
    monkeypatch.setattr(f"{pipeline}.cleanup_output_staging", lambda *a, **k: None)
    monkeypatch.setattr(f"{pipeline}.log_plan_steps", lambda *a, **k: None)
    monkeypatch.setattr(f"{pipeline}.record_step", lambda *a, **k: None)

    if sidecar_error is not None:

        def boom(*_a, **_k):
            raise sidecar_error

        monkeypatch.setattr(folder_output, "emit_sidecars", boom)

    task = DownloadTask(
        task_id="task-1",
        source="prowlarr",
        title="Mort",
        author="Terry Pratchett",
        year="1987",
        format="epub",
        identifiers={"isbn_13": "9780552131063"},
    )

    statuses = []
    result = folder_output.process_folder_output(
        temp_file,
        task,
        Event(),
        lambda status, message=None: statuses.append((status, message)),
    )
    return result, statuses, delivered, item_dir


def test_delivery_writes_sidecar_when_enabled(monkeypatch, tmp_path):
    result, statuses, delivered, item_dir = run_folder_output(
        monkeypatch,
        tmp_path,
        config_values={
            "METADATA_SIDECAR_ENABLED": True,
            "METADATA_SIDECAR_FORMATS": ["audiobookshelf", "cwa"],
        },
    )

    assert result == str(delivered)
    assert statuses[-1] == ("complete", "Complete")
    assert (item_dir / "metadata.json").exists()
    assert (item_dir / "Mort.epub.cwa.json").exists()
    assert json.loads((item_dir / "metadata.json").read_text())["title"] == "Mort"


def test_delivery_writes_nothing_when_disabled(monkeypatch, tmp_path):
    result, statuses, delivered, item_dir = run_folder_output(
        monkeypatch, tmp_path, config_values={}
    )

    assert result == str(delivered)
    assert statuses[-1] == ("complete", "Complete")
    assert not (item_dir / "metadata.json").exists()
    assert not (item_dir / "Mort.epub.cwa.json").exists()


def test_delivery_succeeds_when_sidecar_emission_raises(monkeypatch, tmp_path):
    """Delivery semantics are unchanged even if sidecar emission blows up."""
    result, statuses, delivered, _item_dir = run_folder_output(
        monkeypatch,
        tmp_path,
        config_values={
            "METADATA_SIDECAR_ENABLED": True,
            "METADATA_SIDECAR_FORMATS": ["audiobookshelf"],
        },
        sidecar_error=OSError("disk full"),
    )

    assert result == str(delivered)
    assert statuses[-1] == ("complete", "Complete")

"""Tests for generic metadata sidecar export."""

import json
from pathlib import Path

import pytest

from shelfmark.core.models import DownloadTask
from shelfmark.download.sidecar import available_sidecar_formats, get_sidecar_formatter
from shelfmark.download.sidecar.formatters.audiobookshelf import format_audiobookshelf
from shelfmark.download.sidecar.formatters.cwa import build_cwa_manifest, format_cwa
from shelfmark.download.sidecar.model import build_sidecar_metadata
from shelfmark.download.sidecar.writer import emit_sidecars, resolve_enabled_formats


def make_task(**overrides) -> DownloadTask:
    fields = {
        "task_id": "task-1",
        "source": "prowlarr",
        "title": "Mort",
        "author": "Terry Pratchett",
        "year": "1987",
        "format": "epub",
    }
    fields.update(overrides)
    return DownloadTask(**fields)


def deliver(tmp_path: Path, *, organized: bool = True, count: int = 1) -> tuple[Path, list[Path]]:
    """Create a destination plus delivered files, optionally in an item folder."""
    destination = tmp_path / "library"
    item_dir = destination / "Terry Pratchett" / "Mort (1987)" if organized else destination
    item_dir.mkdir(parents=True, exist_ok=True)

    paths = []
    for index in range(count):
        suffix = "" if count == 1 else f" - Part {index + 1}"
        path = item_dir / f"Mort{suffix}.epub"
        path.write_text("book")
        paths.append(path)
    return destination, paths


def configure(monkeypatch, **values) -> None:
    """Patch config.get with a dict-backed lambda matching the real signature."""
    import shelfmark.core.config as core_config

    monkeypatch.setattr(
        core_config.config,
        "get",
        lambda key, default=None, **_kwargs: values.get(key, default),
    )


# --- normalized model -------------------------------------------------------


def test_build_metadata_normalizes_and_drops_blanks(tmp_path):
    destination, paths = deliver(tmp_path)
    task = make_task(
        subtitle="   ",
        series_name="Discworld",
        series_position=4.0,
        language="eng",
        identifiers={"ISBN_13": " 9780552131063 ", "asin": ""},
        authors=["Terry Pratchett", "Terry Pratchett"],
        genres=["Fantasy", ""],
    )

    meta = build_sidecar_metadata(task, delivered_paths=paths, destination=destination)

    assert meta.subtitle is None
    assert meta.language == "en"
    # Blank identifier values are dropped; keys are lowercased and trimmed.
    assert meta.identifiers == {"isbn_13": "9780552131063"}
    # Duplicates and empty entries are removed from list fields.
    assert meta.authors == ["Terry Pratchett"]
    assert meta.genres == ["Fantasy"]


def test_authors_falls_back_to_display_author(tmp_path):
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)
    assert meta.authors == ["Terry Pratchett"]


def test_item_dir_is_none_for_flat_delivery(tmp_path):
    """Files dropped straight into the library root have no item folder."""
    destination, paths = deliver(tmp_path, organized=False)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)
    assert meta.item_dir is None


def test_item_dir_rejects_a_shared_author_folder(tmp_path):
    """The default organize template puts the title in the filename, not a folder.

    `{Author}/{Title} ({Year})` delivers straight into the author folder, which
    is shared with every other book by that author.
    """
    destination = tmp_path / "library"
    author_dir = destination / "Terry Pratchett"
    author_dir.mkdir(parents=True)
    delivered = author_dir / "Mort (1987).epub"
    delivered.write_text("book")
    # A book by the same author that arrived earlier.
    (author_dir / "Guards! Guards! (1989).epub").write_text("book")

    meta = build_sidecar_metadata(make_task(), delivered_paths=[delivered], destination=destination)

    assert meta.item_dir is None
    assert format_audiobookshelf(meta) == []
    assert not (author_dir / "metadata.json").exists()


def test_item_dir_accepts_a_folder_holding_only_this_book(tmp_path):
    destination = tmp_path / "library"
    item_dir = destination / "Terry Pratchett" / "Mort (1987)"
    item_dir.mkdir(parents=True)
    delivered = item_dir / "Mort.epub"
    delivered.write_text("book")
    # Non-content files must not make the folder look shared.
    (item_dir / "cover.jpg").write_text("img")

    meta = build_sidecar_metadata(make_task(), delivered_paths=[delivered], destination=destination)

    assert meta.item_dir == item_dir


def test_item_dir_survives_a_symlinked_destination(tmp_path):
    """Delivered paths come back resolved; the configured destination does not."""
    real = tmp_path / "real-library"
    item_dir = real / "Terry Pratchett" / "Mort (1987)"
    item_dir.mkdir(parents=True)
    delivered = item_dir / "Mort.epub"
    delivered.write_text("book")

    link = tmp_path / "library"
    link.symlink_to(real, target_is_directory=True)

    meta = build_sidecar_metadata(make_task(), delivered_paths=[delivered], destination=link)

    assert meta.item_dir == item_dir


def test_item_dir_never_resolves_to_the_library_root(tmp_path):
    """Files split across sibling folders must not collapse onto the library root."""
    destination = tmp_path / "library"
    first = destination / "Author A" / "Book One.epub"
    second = destination / "Author B" / "Book Two.epub"
    for path in (first, second):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("book")

    meta = build_sidecar_metadata(
        make_task(), delivered_paths=[first, second], destination=destination
    )

    # Their common ancestor is the library root, which belongs to every book.
    assert meta.item_dir is None
    assert format_audiobookshelf(meta) == []
    assert not (destination / "metadata.json").exists()


def test_item_dir_allows_common_ancestor_below_destination(tmp_path):
    """An audiobook split into per-disc subfolders still has its own item folder."""
    destination = tmp_path / "library"
    item_dir = destination / "Terry Pratchett" / "Mort (1987)"
    first = item_dir / "Disc 1" / "part1.mp3"
    second = item_dir / "Disc 2" / "part2.mp3"
    for path in (first, second):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("audio")

    meta = build_sidecar_metadata(
        make_task(), delivered_paths=[first, second], destination=destination
    )

    assert meta.item_dir == item_dir


def test_item_dir_rejects_paths_outside_destination(tmp_path):
    destination = tmp_path / "library"
    destination.mkdir()
    outside = tmp_path / "elsewhere" / "Book.epub"
    outside.parent.mkdir(parents=True)
    outside.write_text("book")

    meta = build_sidecar_metadata(make_task(), delivered_paths=[outside], destination=destination)

    assert meta.item_dir is None


def test_item_dir_resolves_for_organized_delivery(tmp_path):
    destination, paths = deliver(tmp_path, count=3)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)
    assert meta.item_dir == paths[0].parent


# --- audiobookshelf formatter ----------------------------------------------


def test_audiobookshelf_emits_expected_schema(tmp_path):
    destination, paths = deliver(tmp_path)
    task = make_task(
        series_name="Discworld",
        series_position=4.0,
        language="eng",
        publisher="Corgi",
        description="A novel.",
        narrators=["Nigel Planer"],
        genres=["Fantasy"],
        identifiers={"isbn_13": "9780552131063", "asin": "B000W932VS"},
    )
    meta = build_sidecar_metadata(task, delivered_paths=paths, destination=destination)

    outputs = format_audiobookshelf(meta)

    assert len(outputs) == 1
    assert outputs[0].path == paths[0].parent / "metadata.json"

    payload = json.loads(outputs[0].content)
    assert payload["title"] == "Mort"
    assert payload["authors"] == ["Terry Pratchett"]
    assert payload["narrators"] == ["Nigel Planer"]
    # ABS parses series entries as "Name #Sequence".
    assert payload["series"] == ["Discworld #4"]
    assert payload["publishedYear"] == "1987"
    assert payload["publisher"] == "Corgi"
    assert payload["isbn"] == "9780552131063"
    assert payload["asin"] == "B000W932VS"
    assert payload["language"] == "en"


def test_audiobookshelf_omits_unknown_fields_entirely(tmp_path):
    """Unknown values must be absent, not null, so ABS uses its other sources."""
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)

    payload = json.loads(format_audiobookshelf(meta)[0].content)

    for absent in ("isbn", "asin", "publisher", "description", "narrators", "series", "subtitle"):
        assert absent not in payload


def test_audiobookshelf_integer_series_position_has_no_decimal(tmp_path):
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(
        make_task(series_name="Discworld", series_position=4.0),
        delivered_paths=paths,
        destination=destination,
    )
    assert json.loads(format_audiobookshelf(meta)[0].content)["series"] == ["Discworld #4"]


def test_audiobookshelf_keeps_fractional_series_position(tmp_path):
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(
        make_task(series_name="Discworld", series_position=1.5),
        delivered_paths=paths,
        destination=destination,
    )
    assert json.loads(format_audiobookshelf(meta)[0].content)["series"] == ["Discworld #1.5"]


def test_audiobookshelf_skips_flat_delivery(tmp_path):
    """Never write metadata.json into the library root: it would describe everything."""
    destination, paths = deliver(tmp_path, organized=False)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)

    assert format_audiobookshelf(meta) == []


# --- cwa formatter ----------------------------------------------------------


def test_cwa_maps_identifiers_to_calibre_columns(tmp_path):
    destination, paths = deliver(tmp_path)
    task = make_task(
        identifiers={"isbn_13": "9780552131063", "asin": "B000W932VS"},
        metadata_provider="hardcover",
        metadata_provider_id="379631",
    )
    meta = build_sidecar_metadata(task, delivered_paths=paths, destination=destination)

    outputs = format_cwa(meta)

    assert len(outputs) == 1
    assert outputs[0].path == paths[0].with_name("Mort.epub.cwa.json")

    payload = json.loads(outputs[0].content)
    assert payload["identifiers"]["isbn"] == "9780552131063"
    assert payload["identifiers"]["asin"] == "B000W932VS"
    assert payload["identifiers"]["hardcover-id"] == "379631"
    assert payload["provenance"]["provider"] == "hardcover"


def test_cwa_prefers_isbn13_over_isbn10(tmp_path):
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(
        make_task(identifiers={"isbn_10": "0552131067", "isbn_13": "9780552131063"}),
        delivered_paths=paths,
        destination=destination,
    )
    assert build_cwa_manifest(meta)["identifiers"]["isbn"] == "9780552131063"


def test_cwa_writes_one_sidecar_per_delivered_file(tmp_path):
    destination, paths = deliver(tmp_path, count=3)
    meta = build_sidecar_metadata(
        make_task(identifiers={"isbn_13": "9780552131063"}),
        delivered_paths=paths,
        destination=destination,
    )

    outputs = format_cwa(meta)

    assert len(outputs) == 3
    assert {o.path.name for o in outputs} == {f"{p.name}.cwa.json" for p in paths}


def test_cwa_returns_none_when_no_identifier_is_known(tmp_path):
    """A sidecar's presence must always mean it carries real data.

    The release source is always known, so it alone must not be enough to
    justify writing a file.
    """
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(make_task(), delivered_paths=paths, destination=destination)

    assert meta.source == "prowlarr"
    assert build_cwa_manifest(meta) is None
    assert format_cwa(meta) == []


def test_cwa_does_not_invent_a_provider_id(tmp_path):
    """A provider without an id must not produce a "<provider>-id" identifier."""
    destination, paths = deliver(tmp_path)
    meta = build_sidecar_metadata(
        make_task(metadata_provider="hardcover", metadata_provider_id="   "),
        delivered_paths=paths,
        destination=destination,
    )
    # A blank id yields no identifier at all, so there is nothing worth writing.
    assert build_cwa_manifest(meta) is None

    # With a real id alongside it, the provider identifier appears exactly once.
    with_id = build_sidecar_metadata(
        make_task(metadata_provider="hardcover", metadata_provider_id="379631"),
        delivered_paths=paths,
        destination=destination,
    )
    assert build_cwa_manifest(with_id)["identifiers"]["hardcover-id"] == "379631"


# --- registry ---------------------------------------------------------------


def test_builtin_formatters_are_registered():
    names = {f.name for f in available_sidecar_formats()}
    assert {"audiobookshelf", "cwa"} <= names


def test_unknown_formatter_resolves_to_none():
    assert get_sidecar_formatter("nope") is None


# --- writer -----------------------------------------------------------------


def test_disabled_by_default_writes_nothing(tmp_path, monkeypatch):
    destination, paths = deliver(tmp_path)
    configure(monkeypatch)

    assert emit_sidecars(make_task(), paths, destination=destination) == []
    assert not (paths[0].parent / "metadata.json").exists()


def test_enabled_with_no_formats_writes_nothing(tmp_path, monkeypatch):
    destination, paths = deliver(tmp_path)
    configure(monkeypatch, METADATA_SIDECAR_ENABLED=True, METADATA_SIDECAR_FORMATS=[])

    assert emit_sidecars(make_task(), paths, destination=destination) == []


def test_emit_writes_selected_formats(tmp_path, monkeypatch):
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["audiobookshelf"],
    )

    written = emit_sidecars(
        make_task(identifiers={"isbn_13": "9780552131063"}), paths, destination=destination
    )

    assert written == [paths[0].parent / "metadata.json"]
    # Only the selected format is written.
    assert not paths[0].with_name("Mort.epub.cwa.json").exists()


def test_unknown_configured_format_is_skipped(tmp_path, monkeypatch):
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["audiobookshelf", "not-a-format"],
    )

    written = emit_sidecars(make_task(), paths, destination=destination)

    assert written == [paths[0].parent / "metadata.json"]


def test_formatter_failure_does_not_break_other_formats(tmp_path, monkeypatch):
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["cwa", "audiobookshelf"],
    )

    import shelfmark.download.sidecar as sidecar_registry

    real = sidecar_registry.get_sidecar_formatter

    def exploding(name):
        registration = real(name)
        if name == "cwa":

            def boom(_meta):
                msg = "formatter exploded"
                raise ValueError(msg)

            return type(registration)(
                name=registration.name,
                label=registration.label,
                description=registration.description,
                formatter=boom,
            )
        return registration

    monkeypatch.setattr("shelfmark.download.sidecar.writer.get_sidecar_formatter", exploding)

    written = emit_sidecars(
        make_task(identifiers={"isbn_13": "9780552131063"}), paths, destination=destination
    )

    # The healthy formatter still produced its file.
    assert written == [paths[0].parent / "metadata.json"]


def test_write_failure_is_contained(tmp_path, monkeypatch):
    """A failed sidecar write must never fail a download that is already on disk."""
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["audiobookshelf"],
    )

    def failing_write(_path, _data):
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr("shelfmark.download.sidecar.writer.atomic_replace_write", failing_write)

    assert emit_sidecars(make_task(), paths, destination=destination) == []


def test_rewrite_replaces_instead_of_accumulating(tmp_path, monkeypatch):
    """Redelivering a book updates the sidecar in place, no <name>_1.json."""
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["cwa"],
    )

    task = make_task(identifiers={"isbn_13": "9780552131063"})
    emit_sidecars(task, paths, destination=destination)
    emit_sidecars(
        make_task(identifiers={"isbn_13": "9780552131063", "asin": "B000W932VS"}),
        paths,
        destination=destination,
    )

    item_dir = paths[0].parent
    sidecars = sorted(p.name for p in item_dir.glob("*.json"))
    assert sidecars == ["Mort.epub.cwa.json"]
    payload = json.loads((item_dir / "Mort.epub.cwa.json").read_text())
    assert payload["identifiers"]["asin"] == "B000W932VS"
    # No temp files were left behind.
    assert not [p for p in item_dir.iterdir() if p.name.startswith(".")]


def test_existing_metadata_json_is_never_overwritten(tmp_path, monkeypatch):
    """Audiobookshelf owns this file when "Store metadata with item" is on."""
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["audiobookshelf"],
    )

    curated = paths[0].parent / "metadata.json"
    curated.write_text('{"title": "Curated By User"}\n')

    assert emit_sidecars(make_task(), paths, destination=destination) == []
    assert json.loads(curated.read_text())["title"] == "Curated By User"


def test_sidecars_are_readable_by_other_users(tmp_path, monkeypatch):
    """A sidecar only the Shelfmark user can read defeats its own purpose."""
    destination, paths = deliver(tmp_path)
    configure(
        monkeypatch,
        METADATA_SIDECAR_ENABLED=True,
        METADATA_SIDECAR_FORMATS=["audiobookshelf"],
    )

    written = emit_sidecars(make_task(), paths, destination=destination)

    assert written
    mode = written[0].stat().st_mode & 0o777
    assert mode & 0o044, f"sidecar is not group/world readable: {oct(mode)}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["cwa", "CWA", " audiobookshelf "], ["cwa", "audiobookshelf"]),
        ("cwa, audiobookshelf", ["cwa", "audiobookshelf"]),
        (None, []),
        ("", []),
    ],
)
def test_resolve_enabled_formats(monkeypatch, raw, expected):
    configure(monkeypatch, METADATA_SIDECAR_FORMATS=raw)
    assert resolve_enabled_formats() == expected

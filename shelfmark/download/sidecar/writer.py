"""Sidecar emission for completed downloads.

Entry point for output handlers. Emission is opt-in and best-effort: when it is
disabled, or a formatter raises, or a write fails, ordinary delivery behavior is
completely unchanged and the download still succeeds. A sidecar is regenerable
metadata, never a reason to fail a book the user already has on disk.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import shelfmark.core.config as core_config
from shelfmark.core.logger import setup_logger
from shelfmark.download.fs import atomic_replace_write
from shelfmark.download.sidecar import get_sidecar_formatter
from shelfmark.download.sidecar.model import build_sidecar_metadata

if TYPE_CHECKING:
    from pathlib import Path

    from shelfmark.core.models import DownloadTask

logger = setup_logger(__name__)

SIDECAR_ENABLED_KEY = "METADATA_SIDECAR_ENABLED"
SIDECAR_FORMATS_KEY = "METADATA_SIDECAR_FORMATS"

# A formatter is user-facing extension code; keep delivery alive whatever it does.
_FORMATTER_ERRORS = (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError)


def sidecar_export_enabled(user_id: int | None = None) -> bool:
    """Check whether metadata sidecar export is turned on."""
    return bool(core_config.config.get(SIDECAR_ENABLED_KEY, False, user_id=user_id))


def resolve_enabled_formats(user_id: int | None = None) -> list[str]:
    """Return the sidecar format names the user has enabled."""
    raw = core_config.config.get(SIDECAR_FORMATS_KEY, None, user_id=user_id)

    if isinstance(raw, str):
        candidates = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list | tuple):
        candidates = [str(part).strip() for part in raw]
    else:
        candidates = []

    formats: list[str] = []
    for candidate in candidates:
        name = candidate.lower()
        if name and name not in formats:
            formats.append(name)
    return formats


def emit_sidecars(
    task: DownloadTask,
    final_paths: list[Path],
    *,
    destination: Path | None = None,
) -> list[Path]:
    """Write metadata sidecars for a completed delivery.

    Returns the paths written, which is empty whenever export is disabled or
    nothing could be emitted. Never raises.
    """
    if not final_paths or not sidecar_export_enabled(task.user_id):
        return []

    formats = resolve_enabled_formats(task.user_id)
    if not formats:
        logger.debug(
            "Task %s: sidecar export enabled but no formats selected", getattr(task, "task_id", "?")
        )
        return []

    task_id = getattr(task, "task_id", "?")
    metadata = build_sidecar_metadata(task, delivered_paths=final_paths, destination=destination)

    written: list[Path] = []
    for name in formats:
        registration = get_sidecar_formatter(name)
        if registration is None:
            logger.warning("Task %s: unknown sidecar format %r; skipping", task_id, name)
            continue

        try:
            outputs = registration.formatter(metadata)
        except _FORMATTER_ERRORS:
            logger.exception("Task %s: sidecar formatter %r failed", task_id, name)
            continue

        for output in outputs:
            try:
                atomic_replace_write(output.path, output.content)
            except OSError:
                logger.exception(
                    "Task %s: could not write %s sidecar to %s", task_id, name, output.path
                )
                continue
            written.append(output.path)
            logger.info("Task %s: wrote %s sidecar %s", task_id, name, output.path)

    return written

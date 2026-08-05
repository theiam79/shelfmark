"""Normalized metadata export model for completed downloads.

This is the provider-agnostic and consumer-agnostic middle layer described in
the sidecar export flow:

    release source -> DownloadTask -> SidecarMetadata -> formatter -> sidecar file(s)

Formatters render this model into one tool-specific output each. Nothing here
knows about any particular downstream consumer, and nothing here invents data:
every field is populated only from values the task genuinely carries.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from shelfmark.core.naming import derive_primary_title, normalize_language_code

if TYPE_CHECKING:
    from shelfmark.core.models import DownloadTask


def _clean_text(value: object) -> str | None:
    """Return a trimmed string, or None when the value is absent or blank."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return str(value)
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    return trimmed or None


def _clean_list(values: object) -> list[str]:
    """Return a de-duplicated list of non-empty strings, preserving order."""
    if not isinstance(values, list | tuple):
        return []
    cleaned: list[str] = []
    for value in values:
        text = _clean_text(value)
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def _resolve(path: Path) -> Path:
    """Resolve a path for comparison, tolerating paths that do not exist."""
    try:
        return path.resolve()
    except OSError:
        return path


def _content_suffixes(content_type: str | None) -> set[str]:
    """Return the file extensions that count as deliverable content."""
    from shelfmark.download.postprocess.scan import get_supported_formats

    try:
        formats = get_supported_formats(content_type)
    except AttributeError, KeyError, TypeError, ValueError:
        formats = []
    return {str(fmt).lower().lstrip(".") for fmt in formats if fmt}


def _clean_identifiers(values: object) -> dict[str, str]:
    """Return only identifiers that carry a genuine, non-empty value."""
    if not isinstance(values, dict):
        return {}
    cleaned: dict[str, str] = {}
    for key, value in values.items():
        key_text = _clean_text(key)
        value_text = _clean_text(value)
        if key_text and value_text:
            cleaned[key_text.lower()] = value_text
    return cleaned


@dataclass(frozen=True)
class SidecarMetadata:
    """Provider-agnostic view of a delivered download.

    Every field is optional except `title`, because release sources vary widely
    in what they expose. Formatters are expected to omit unknown values rather
    than emit placeholders for them.
    """

    title: str
    subtitle: str | None = None
    authors: list[str] = field(default_factory=list)
    narrators: list[str] = field(default_factory=list)
    series_name: str | None = None
    series_position: float | None = None
    year: str | None = None
    language: str | None = None
    publisher: str | None = None
    description: str | None = None
    genres: list[str] = field(default_factory=list)

    # Known identifiers, keyed by lowercase scheme (isbn_13, asin, ...).
    identifiers: dict[str, str] = field(default_factory=dict)

    # Release provenance.
    source: str | None = None
    source_url: str | None = None
    metadata_provider: str | None = None
    metadata_provider_id: str | None = None
    metadata_source_url: str | None = None

    # Delivery state.
    content_type: str | None = None
    file_format: str | None = None
    delivered_paths: list[Path] = field(default_factory=list)
    destination: Path | None = None

    @property
    def primary_title(self) -> str:
        """Title with any trailing subtitle removed."""
        return derive_primary_title(self.title, self.subtitle) or self.title

    @property
    def item_dir(self) -> Path | None:
        """Directory holding the delivered files, when they share a dedicated one.

        Returns None when the files are not grouped in their own folder, which
        is how a formatter tells "this book has an item directory" apart from
        "these files were dropped loose into the library root".
        """
        if not self.delivered_paths:
            return None

        parents = {path.parent for path in self.delivered_paths}
        if len(parents) == 1:
            candidate = parents.pop()
        else:
            # Files were split across directories (for example an audiobook with
            # per-disc subfolders); fall back to their common ancestor.
            try:
                candidate = Path(os.path.commonpath([str(parent) for parent in parents]))
            except ValueError:
                # Different drives on Windows: no common ancestor exists.
                return None

        return candidate if self._is_dedicated_item_dir(candidate) else None

    def _is_dedicated_item_dir(self, candidate: Path) -> bool:
        """Check that a directory belongs to this item alone.

        Two ways a directory can be shared, both of which must be rejected
        because an item-scoped sidecar written there would describe unrelated
        books and be replaced by the next download:

        1. The library root itself, which holds every book.
        2. An author or series folder. The default organize template
           (`{Author}/{Title} ({Year})`) puts the title in the *filename*, so
           delivered files land directly in a folder shared with every other
           book by that author.

        The second case cannot be detected from the path alone, so the folder
        is inspected: if it holds content files that were not part of this
        delivery, it belongs to more than this book.
        """
        if self.destination is None:
            return True

        # Compare resolved paths: delivered paths come back resolved from the
        # transfer layer, while `destination` is the raw configured path, so a
        # symlinked library would otherwise never look like a parent.
        candidate_resolved = _resolve(candidate)
        destination_resolved = _resolve(self.destination)
        if candidate_resolved == destination_resolved:
            return False
        if not candidate_resolved.is_relative_to(destination_resolved):
            return False

        return not self._holds_foreign_content(candidate)

    def _holds_foreign_content(self, candidate: Path) -> bool:
        """Check whether a directory holds content files from another item."""
        delivered = {_resolve(path) for path in self.delivered_paths}
        content_suffixes = _content_suffixes(self.content_type)

        try:
            entries = list(candidate.iterdir())
        except OSError:
            # Unreadable directory: assume shared rather than risk a bad write.
            return True

        for entry in entries:
            try:
                if entry.is_dir():
                    continue
            except OSError:
                continue
            if entry.suffix.lower().lstrip(".") not in content_suffixes:
                continue
            if _resolve(entry) not in delivered:
                return True
        return False


def build_sidecar_metadata(
    task: DownloadTask,
    *,
    delivered_paths: list[Path],
    destination: Path | None = None,
) -> SidecarMetadata:
    """Build the normalized export model from a completed download task.

    Called only once the final delivered paths are known, so `delivered_paths`
    always reflects files that actually exist at their permanent location.
    """
    authors = _clean_list(getattr(task, "authors", None))
    single_author = _clean_text(task.author)
    if single_author and single_author not in authors:
        # `author` is the display string; keep it as a fallback when the richer
        # multi-author list was never populated.
        authors = authors or [single_author]

    file_format = _clean_text(task.format)
    if not file_format and delivered_paths:
        file_format = delivered_paths[0].suffix.lstrip(".") or None

    return SidecarMetadata(
        title=_clean_text(task.title) or "Unknown",
        subtitle=_clean_text(task.subtitle),
        authors=authors,
        narrators=_clean_list(getattr(task, "narrators", None)),
        series_name=_clean_text(task.series_name),
        series_position=task.series_position,
        year=_clean_text(task.year),
        language=normalize_language_code(task.language) or None,
        publisher=_clean_text(getattr(task, "publisher", None)),
        description=_clean_text(getattr(task, "description", None)),
        genres=_clean_list(getattr(task, "genres", None)),
        identifiers=_clean_identifiers(getattr(task, "identifiers", None)),
        source=_clean_text(task.source),
        source_url=_clean_text(task.source_url),
        metadata_provider=_clean_text(getattr(task, "metadata_provider", None)),
        metadata_provider_id=_clean_text(getattr(task, "metadata_provider_id", None)),
        metadata_source_url=_clean_text(getattr(task, "metadata_source_url", None)),
        content_type=_clean_text(task.content_type),
        file_format=file_format,
        delivered_paths=list(delivered_paths),
        destination=destination,
    )

"""Audiobookshelf `metadata.json` sidecar formatter.

Audiobookshelf reads a `metadata.json` from a library item's own folder during
a scan and merges it in as a local metadata source (see its
`AbsMetadataFileScanner` / `abmetadataGenerator.parseJson`). Only the keys it
recognizes for a book are emitted, with the types it expects: string arrays for
authors, narrators, series, genres and tags; strings elsewhere.

Unknown values are omitted rather than written as null, so ABS falls back to
its other metadata sources instead of recording a blank.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from shelfmark.core.logger import setup_logger
from shelfmark.core.naming import format_series_position
from shelfmark.download.sidecar import SidecarOutput, register_sidecar_formatter

if TYPE_CHECKING:
    from shelfmark.download.sidecar.model import SidecarMetadata

logger = setup_logger(__name__)

METADATA_FILENAME = "metadata.json"

# Identifier schemes ABS understands, in the order we prefer them.
_ISBN_KEYS = ("isbn_13", "isbn13", "isbn", "isbn_10", "isbn10")
_ASIN_KEYS = ("asin",)


def _first_identifier(meta: SidecarMetadata, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = meta.identifiers.get(key)
        if value:
            return value
    return None


def _build_series_entries(meta: SidecarMetadata) -> list[str]:
    """Build ABS series strings ("Name #Position"), which it parses on read."""
    if not meta.series_name:
        return []

    position = format_series_position(meta.series_position)
    if position:
        return [f"{meta.series_name} #{position}"]
    return [meta.series_name]


def build_audiobookshelf_metadata(meta: SidecarMetadata) -> dict[str, Any]:
    """Build the ABS book metadata mapping, omitting anything unknown."""
    payload: dict[str, Any] = {"title": meta.primary_title}

    if meta.subtitle:
        payload["subtitle"] = meta.subtitle
    if meta.authors:
        payload["authors"] = meta.authors
    if meta.narrators:
        payload["narrators"] = meta.narrators

    series = _build_series_entries(meta)
    if series:
        payload["series"] = series

    if meta.genres:
        payload["genres"] = meta.genres
    if meta.year:
        # ABS expects publishedYear as a string.
        payload["publishedYear"] = meta.year
    if meta.publisher:
        payload["publisher"] = meta.publisher
    if meta.description:
        payload["description"] = meta.description

    isbn = _first_identifier(meta, _ISBN_KEYS)
    if isbn:
        payload["isbn"] = isbn

    asin = _first_identifier(meta, _ASIN_KEYS)
    if asin:
        payload["asin"] = asin

    if meta.language:
        payload["language"] = meta.language

    return payload


@register_sidecar_formatter(
    "audiobookshelf",
    label="Audiobookshelf (metadata.json)",
    description=(
        "Writes a metadata.json into each delivered book folder, which "
        "Audiobookshelf reads as a local metadata source when it scans. "
        "Requires file organization to place books in their own folders."
    ),
)
def format_audiobookshelf(meta: SidecarMetadata) -> list[SidecarOutput]:
    """Render one metadata.json for the delivered library item."""
    item_dir = meta.item_dir
    if item_dir is None:
        # Without a dedicated item folder there is nowhere safe to put this:
        # a metadata.json at the library root would describe the whole library
        # and be overwritten by every subsequent download.
        logger.warning(
            "Skipping Audiobookshelf sidecar for %r: delivered files are not in "
            "their own folder. Enable file organization to use this format.",
            meta.title,
        )
        return []

    target = item_dir / METADATA_FILENAME
    if target.exists():
        # Audiobookshelf writes this same file itself when "Store metadata with
        # item" is enabled, and it is the authoritative copy of whatever the
        # user has curated in the UI. Replacing it would silently revert their
        # edits, so an existing file is always left alone.
        logger.info(
            "Leaving existing %s alone for %r: it may be owned by Audiobookshelf",
            target,
            meta.title,
        )
        return []

    payload = build_audiobookshelf_metadata(meta)
    content = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    return [SidecarOutput(path=target, content=content.encode("utf-8"))]

"""Calibre-Web Automated provenance sidecar formatter.

Writes `<delivered file>.cwa.json` next to each delivered file, carrying the
identifiers and release provenance we genuinely know. Identifier keys use
Calibre's hyphenated identifier-column convention (`isbn`, `asin`,
`hardcover-id`), while the provenance block keeps snake_case field names.

Nothing is inferred: when no identifier and no provider are known, no file is
written at all, so a sidecar's presence always means it carries real data.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from shelfmark.download.sidecar import SidecarOutput, register_sidecar_formatter

if TYPE_CHECKING:
    from shelfmark.download.sidecar.model import SidecarMetadata

SIDECAR_SUFFIX = ".cwa.json"
SCHEMA_VERSION = 1

# Normalized identifier scheme -> Calibre identifier column name.
_CALIBRE_IDENTIFIER_KEYS = {
    "isbn": "isbn",
    "isbn_10": "isbn",
    "isbn10": "isbn",
    "isbn_13": "isbn",
    "isbn13": "isbn",
    "asin": "asin",
    "goodreads": "goodreads",
    "google": "google",
    "openlibrary": "openlibrary",
}


def build_calibre_identifiers(meta: SidecarMetadata) -> dict[str, str]:
    """Map known identifiers onto Calibre identifier-column names."""
    identifiers: dict[str, str] = {}

    # ISBN-13 is preferred over ISBN-10 when both are present.
    for key in ("isbn_13", "isbn13", "isbn", "isbn_10", "isbn10"):
        value = meta.identifiers.get(key)
        if value:
            identifiers["isbn"] = value
            break

    for key, value in meta.identifiers.items():
        calibre_key = _CALIBRE_IDENTIFIER_KEYS.get(key)
        if calibre_key and calibre_key not in identifiers:
            identifiers[calibre_key] = value

    # A metadata provider id becomes a "<provider>-id" identifier.
    if meta.metadata_provider and meta.metadata_provider_id:
        identifiers[f"{meta.metadata_provider}-id"] = meta.metadata_provider_id

    return identifiers


def build_cwa_manifest(meta: SidecarMetadata) -> dict[str, Any] | None:
    """Build the CWA manifest, or None when nothing is genuinely known."""
    identifiers = build_calibre_identifiers(meta)

    provenance: dict[str, Any] = {}
    if meta.metadata_provider:
        provenance["provider"] = meta.metadata_provider
    if meta.metadata_provider_id:
        provenance["provider_id"] = meta.metadata_provider_id
    if meta.metadata_source_url:
        provenance["provider_url"] = meta.metadata_source_url
    if meta.source:
        provenance["release_source"] = meta.source
    if meta.source_url:
        provenance["release_url"] = meta.source_url

    # Release source and URL are always known, so they cannot be what makes a
    # sidecar worth writing: without a real identifier or a provider record,
    # the file would carry nothing the filename does not already say.
    if not identifiers:
        return None

    manifest: dict[str, Any] = {"version": SCHEMA_VERSION}
    if identifiers:
        manifest["identifiers"] = identifiers
    if provenance:
        manifest["provenance"] = provenance
    return manifest


@register_sidecar_formatter(
    "cwa",
    label="Calibre-Web Automated (.cwa.json)",
    description=(
        "Writes a <filename>.cwa.json next to each delivered file containing "
        "known identifiers and release provenance. Nothing is written when no "
        "identifiers are known for the release."
    ),
)
def format_cwa(meta: SidecarMetadata) -> list[SidecarOutput]:
    """Render one .cwa.json per delivered file."""
    manifest = build_cwa_manifest(meta)
    if manifest is None:
        return []

    content = (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )

    return [
        SidecarOutput(
            path=path.with_name(f"{path.name}{SIDECAR_SUFFIX}"),
            content=content,
        )
        for path in meta.delivered_paths
    ]

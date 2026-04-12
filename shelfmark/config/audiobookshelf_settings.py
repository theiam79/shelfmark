"""Helpers for Audiobookshelf settings validation, option loading, and connection tests."""

from __future__ import annotations

from typing import Any

from shelfmark.core.config import config
from shelfmark.core.logger import setup_logger
from shelfmark.download.outputs.audiobookshelf import (
    AudiobookshelfConfig,
    AudiobookshelfError,
    audiobookshelf_list_libraries,
)

logger = setup_logger(__name__)

_ABS_OPTIONS_CACHE: dict[str, Any] = {
    "key": None,
    "library_options": [],
    "folder_options": [],
}


def _get_abs_cache_key(base_url: str, api_token: str) -> str:
    return f"{base_url}|{hash(api_token)}"


def _get_abs_select_options(
    base_url: str,
    api_token: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    abs_config = AudiobookshelfConfig(
        base_url=base_url.rstrip("/"),
        api_token=api_token,
        library_id="",
        folder_id="",
        verify_tls=True,
    )

    libraries = audiobookshelf_list_libraries(abs_config) or []
    logger.debug("Audiobookshelf libraries response: %s", libraries)

    library_options: list[dict[str, Any]] = []
    folder_options: list[dict[str, Any]] = []

    for library in libraries:
        if not isinstance(library, dict):
            continue

        library_id = library.get("id")
        if library_id is None:
            continue

        library_name = str(library.get("name") or f"Library {library_id}")
        library_id_str = str(library_id)

        library_options.append({"value": library_id_str, "label": library_name})

        folders = library.get("folders") or []
        if not isinstance(folders, list):
            continue

        for folder in folders:
            if not isinstance(folder, dict):
                continue

            folder_id = folder.get("id")
            if folder_id is None:
                continue

            folder_label = str(folder.get("fullPath") or f"Folder {folder_id}")
            folder_options.append(
                {
                    "value": str(folder_id),
                    "label": f"{library_name}: {folder_label}",
                    "childOf": library_id_str,
                }
            )

    logger.debug(
        "Audiobookshelf options built: libraries=%d folders=%d",
        len(library_options),
        len(folder_options),
    )

    cache_key = _get_abs_cache_key(base_url, api_token)
    _ABS_OPTIONS_CACHE.update(
        {
            "key": cache_key,
            "library_options": library_options,
            "folder_options": folder_options,
        }
    )

    return library_options, folder_options


def _get_abs_cached_options(
    base_url: str,
    api_token: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cache_key = _get_abs_cache_key(base_url, api_token)
    if _ABS_OPTIONS_CACHE.get("key") == cache_key:
        return (
            _ABS_OPTIONS_CACHE.get("library_options", []),
            _ABS_OPTIONS_CACHE.get("folder_options", []),
        )

    return _get_abs_select_options(base_url, api_token)


def get_audiobookshelf_library_options() -> list[dict[str, Any]]:
    """Build Audiobookshelf library options dynamically from config."""
    base_url = str(config.get("AUDIOBOOKSHELF_HOST", "") or "").strip().rstrip("/")
    api_token = str(config.get("AUDIOBOOKSHELF_API_TOKEN", "") or "").strip()

    if not base_url or not api_token:
        return []

    cache_key = _get_abs_cache_key(base_url, api_token)

    try:
        library_options, _ = _get_abs_cached_options(base_url, api_token)
    except Exception:
        logger.exception("Failed to fetch Audiobookshelf libraries")
        if _ABS_OPTIONS_CACHE.get("key") == cache_key:
            return _ABS_OPTIONS_CACHE.get("library_options", [])
        return []
    else:
        return library_options


def get_audiobookshelf_folder_options() -> list[dict[str, Any]]:
    """Build Audiobookshelf folder options dynamically from config."""
    base_url = str(config.get("AUDIOBOOKSHELF_HOST", "") or "").strip().rstrip("/")
    api_token = str(config.get("AUDIOBOOKSHELF_API_TOKEN", "") or "").strip()

    if not base_url or not api_token:
        return []

    cache_key = _get_abs_cache_key(base_url, api_token)

    try:
        _, folder_options = _get_abs_cached_options(base_url, api_token)
    except Exception:
        logger.exception("Failed to fetch Audiobookshelf folders")
        if _ABS_OPTIONS_CACHE.get("key") == cache_key:
            return _ABS_OPTIONS_CACHE.get("folder_options", [])
        return []
    else:
        return folder_options


def check_audiobookshelf_connection(
    current_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Test the Audiobookshelf connection using current form values."""
    current_values = current_values or {}

    def _get_value(key: str, default: object = None) -> object:
        value = current_values.get(key)
        if value not in (None, ""):
            return value
        if default is None:
            return config.get(key)
        return config.get(key, default)

    base_url = str(_get_value("AUDIOBOOKSHELF_HOST", "") or "").strip().rstrip("/")
    api_token = str(_get_value("AUDIOBOOKSHELF_API_TOKEN", "") or "").strip()

    if not base_url:
        return {"success": False, "message": "Audiobookshelf URL is required"}
    if not api_token:
        return {"success": False, "message": "Audiobookshelf API token is required"}

    try:
        library_options, _ = _get_abs_select_options(base_url, api_token)
    except AudiobookshelfError as exc:
        return {"success": False, "message": str(exc)}
    else:
        message = "Connected to Audiobookshelf"
        if library_options:
            message = (
                f"Connected to Audiobookshelf ({len(library_options)} libraries)"
            )

        return {"success": True, "message": message}

"""Audiobookshelf output integration for uploading completed audiobook downloads."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

import shelfmark.core.config as core_config
from shelfmark.core.logger import setup_logger
from shelfmark.core.utils import is_audiobook as check_audiobook
from shelfmark.download.outputs import StatusCallback, register_output
from shelfmark.download.staging import (
    STAGE_COPY,
    STAGE_MOVE,
    STAGE_NONE,
    build_staging_dir,
    get_staging_dir,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from threading import Event

    from shelfmark.core.models import DownloadTask

logger = setup_logger(__name__)

AUDIOBOOKSHELF_OUTPUT_MODE = "audiobookshelf"
AUDIOBOOKSHELF_DISPLAY_NAME = "Audiobookshelf"


class AudiobookshelfError(Exception):
    """Raised when Audiobookshelf integration fails."""


@dataclass(frozen=True)
class AudiobookshelfConfig:
    """Configuration required to upload files into Audiobookshelf."""

    base_url: str
    api_token: str
    library_id: str
    folder_id: str
    verify_tls: bool = True


def _parse_str(value: object, label: str) -> str:
    result = str(value or "").strip()
    if not result:
        msg = f"{label} is required"
        raise AudiobookshelfError(msg)
    return result


def build_audiobookshelf_config(
    values: Mapping[str, Any],
    user_id: int | None = None,
) -> AudiobookshelfConfig:
    """Build and validate the effective Audiobookshelf configuration."""
    base_url = str(values.get("AUDIOBOOKSHELF_HOST", "")).strip()
    api_token = str(values.get("AUDIOBOOKSHELF_API_TOKEN", "")).strip()

    if not base_url:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} URL is required"
        raise AudiobookshelfError(msg)
    if not api_token:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} API token is required"
        raise AudiobookshelfError(msg)

    if user_id is not None:
        library_id_val = core_config.config.get(
            "AUDIOBOOKSHELF_LIBRARY_ID",
            values.get("AUDIOBOOKSHELF_LIBRARY_ID"),
            user_id=user_id,
        )
        folder_id_val = core_config.config.get(
            "AUDIOBOOKSHELF_FOLDER_ID",
            values.get("AUDIOBOOKSHELF_FOLDER_ID"),
            user_id=user_id,
        )
    else:
        library_id_val = values.get("AUDIOBOOKSHELF_LIBRARY_ID")
        folder_id_val = values.get("AUDIOBOOKSHELF_FOLDER_ID")

    library_id = _parse_str(library_id_val, f"{AUDIOBOOKSHELF_DISPLAY_NAME} library")
    folder_id = _parse_str(folder_id_val, f"{AUDIOBOOKSHELF_DISPLAY_NAME} folder")

    return AudiobookshelfConfig(
        base_url=base_url.rstrip("/"),
        api_token=api_token,
        library_id=library_id,
        folder_id=folder_id,
        verify_tls=True,
    )


def audiobookshelf_list_libraries(
    abs_config: AudiobookshelfConfig,
) -> list[dict[str, Any]]:
    """Fetch the available Audiobookshelf libraries."""
    url = f"{abs_config.base_url}/api/libraries"
    headers = {"Authorization": f"Bearer {abs_config.api_token}"}

    try:
        response = requests.get(
            url, headers=headers, timeout=30, verify=abs_config.verify_tls
        )
    except requests.exceptions.ConnectionError as exc:
        msg = f"Could not connect to {AUDIOBOOKSHELF_DISPLAY_NAME}"
        raise AudiobookshelfError(msg) from exc
    except requests.exceptions.Timeout as exc:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} connection timed out"
        raise AudiobookshelfError(msg) from exc
    except requests.exceptions.RequestException as exc:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} request failed: {exc}"
        raise AudiobookshelfError(msg) from exc

    if response.status_code in {401, 403}:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} authentication failed"
        raise AudiobookshelfError(msg)

    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as exc:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} request failed ({response.status_code})"
        raise AudiobookshelfError(msg) from exc

    try:
        data = response.json()
    except ValueError as exc:
        msg = f"Invalid {AUDIOBOOKSHELF_DISPLAY_NAME} response"
        raise AudiobookshelfError(msg) from exc

    return data.get("libraries", [])


_MULTIPART_CHUNK_SIZE = 65536


class _StreamingMultipart:
    """Stream a multipart/form-data body without buffering files in memory.

    Implements a ``read()`` interface so that ``requests`` sends the body
    with a ``Content-Length`` header instead of ``Transfer-Encoding: chunked``.
    The ``express-fileupload`` middleware used by Audiobookshelf requires
    ``Content-Length`` to parse the multipart payload.
    """

    def __init__(
        self,
        fields: dict[str, str],
        files: list[tuple[str, Path]],
        boundary: str,
    ) -> None:
        self._boundary = boundary
        self._fields = fields
        self._files = files
        self._length = self._compute_length()
        self._gen = self._parts()
        self._buf = b""

    @property
    def content_type(self) -> str:
        return f"multipart/form-data; boundary={self._boundary}"

    @property
    def content_length(self) -> int:
        return self._length

    def __len__(self) -> int:
        return self._length

    def _compute_length(self) -> int:
        length = 0
        for key, value in self._fields.items():
            length += len(self._field_header(key)) + len(value.encode()) + 2
        for field_name, file_path in self._files:
            length += (
                len(self._file_header(field_name, file_path.name))
                + file_path.stat().st_size
                + 2
            )
        length += len(f"--{self._boundary}--\r\n".encode())
        return length

    def _field_header(self, key: str) -> bytes:
        return (
            f"--{self._boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n'
            f"\r\n"
        ).encode()

    def _file_header(self, field_name: str, filename: str) -> bytes:
        return (
            f"--{self._boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n"
            f"\r\n"
        ).encode()

    def _parts(self) -> Any:
        for key, value in self._fields.items():
            yield self._field_header(key)
            yield value.encode()
            yield b"\r\n"
        for field_name, file_path in self._files:
            yield self._file_header(field_name, file_path.name)
            with file_path.open("rb") as handle:
                while True:
                    chunk = handle.read(_MULTIPART_CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk
            yield b"\r\n"
        yield f"--{self._boundary}--\r\n".encode()

    def read(self, size: int = -1) -> bytes:
        """Read up to *size* bytes, streaming file data from disk."""
        if size is None or size < 0:
            return self._buf + b"".join(self._gen)

        while len(self._buf) < size:
            try:
                self._buf += next(self._gen)
            except StopIteration:
                break

        result = self._buf[:size]
        self._buf = self._buf[size:]
        return result


def audiobookshelf_upload(
    abs_config: AudiobookshelfConfig,
    files: list[Path],
    task: DownloadTask,
) -> None:
    """Upload audiobook files into Audiobookshelf."""
    url = f"{abs_config.base_url}/api/upload"

    form_data: dict[str, str] = {
        "title": task.title or "",
        "library": abs_config.library_id,
        "folder": abs_config.folder_id,
    }
    if task.author:
        form_data["author"] = task.author
    if task.series_name:
        form_data["series"] = task.series_name

    total_size = sum(f.stat().st_size for f in files)
    logger.info(
        "Uploading %d file(s) (%d MB) to %s",
        len(files),
        total_size // (1024 * 1024),
        url,
    )

    import uuid

    boundary = uuid.uuid4().hex
    body = _StreamingMultipart(
        fields=form_data,
        files=[(str(i), fp) for i, fp in enumerate(files)],
        boundary=boundary,
    )

    headers = {
        "Authorization": f"Bearer {abs_config.api_token}",
        "Content-Type": body.content_type,
        "Content-Length": str(body.content_length),
    }

    response = None
    try:
        session = requests.Session()
        req = requests.Request("POST", url, headers=headers, data=body)
        prepared = session.prepare_request(req)
        response = session.send(
            prepared,
            timeout=(30, 1800),
            verify=abs_config.verify_tls,
        )
    except requests.exceptions.ConnectionError as exc:
        msg = f"Could not connect to {AUDIOBOOKSHELF_DISPLAY_NAME}"
        raise AudiobookshelfError(msg) from exc
    except requests.exceptions.Timeout as exc:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} upload timed out"
        raise AudiobookshelfError(msg) from exc
    except requests.exceptions.RequestException as exc:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} upload failed: {exc}"
        raise AudiobookshelfError(msg) from exc

    if response.status_code in {401, 403}:
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} authentication failed"
        raise AudiobookshelfError(msg)

    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as exc:
        message = response.text.strip() if response is not None else ""
        if message:
            message = f": {message[:200]}"
        msg = f"{AUDIOBOOKSHELF_DISPLAY_NAME} upload failed ({response.status_code}){message}"
        raise AudiobookshelfError(msg) from exc


def _supports_audiobookshelf(task: DownloadTask) -> bool:
    return check_audiobook(task.content_type)


def _get_audiobookshelf_settings() -> dict[str, Any]:
    return {
        "AUDIOBOOKSHELF_HOST": core_config.config.get("AUDIOBOOKSHELF_HOST", ""),
        "AUDIOBOOKSHELF_API_TOKEN": core_config.config.get(
            "AUDIOBOOKSHELF_API_TOKEN", ""
        ),
        "AUDIOBOOKSHELF_LIBRARY_ID": core_config.config.get(
            "AUDIOBOOKSHELF_LIBRARY_ID"
        ),
        "AUDIOBOOKSHELF_FOLDER_ID": core_config.config.get("AUDIOBOOKSHELF_FOLDER_ID"),
    }


def _post_process_audiobookshelf(
    temp_file: Path,
    task: DownloadTask,
    cancel_flag: Event,
    status_callback: StatusCallback,
    *,
    preserve_source_on_failure: bool = False,
) -> str | None:
    from shelfmark.download.postprocess.pipeline import (
        CustomScriptContext,
        OutputPlan,
        cleanup_output_staging,
        is_managed_workspace_path,
        maybe_run_custom_script,
        prepare_output_files,
        safe_cleanup_path,
    )

    if cancel_flag.is_set():
        logger.info(
            "Task %s: cancelled before Audiobookshelf upload", task.task_id
        )
        return None

    try:
        abs_config = build_audiobookshelf_config(
            _get_audiobookshelf_settings(),
            user_id=task.user_id,
        )
    except AudiobookshelfError as e:
        logger.warning(
            "Task %s: Audiobookshelf configuration error: %s", task.task_id, e
        )
        status_callback("error", str(e))
        return None

    status_callback("resolving", f"Preparing {AUDIOBOOKSHELF_DISPLAY_NAME} upload")

    stage_action = STAGE_NONE
    if is_managed_workspace_path(temp_file):
        stage_action = STAGE_COPY if preserve_source_on_failure else STAGE_MOVE
    staging_dir = (
        build_staging_dir("audiobookshelf", task.task_id)
        if stage_action != STAGE_NONE
        else get_staging_dir()
    )

    output_plan = OutputPlan(
        mode=AUDIOBOOKSHELF_OUTPUT_MODE,
        stage_action=stage_action,
        staging_dir=staging_dir,
        allow_archive_extraction=True,
    )

    prepared = prepare_output_files(
        temp_file,
        task,
        AUDIOBOOKSHELF_OUTPUT_MODE,
        status_callback,
        output_plan=output_plan,
        preserve_source_on_failure=preserve_source_on_failure,
    )
    if not prepared:
        return None

    logger.debug(
        "Task %s: prepared %d file(s) for Audiobookshelf upload",
        task.task_id,
        len(prepared.files),
    )

    success = False
    try:
        if cancel_flag.is_set():
            logger.info(
                "Task %s: cancelled during Audiobookshelf upload", task.task_id
            )
            return None

        status_callback(
            "resolving",
            f"Uploading to {AUDIOBOOKSHELF_DISPLAY_NAME} ({len(prepared.files)} files)",
        )
        audiobookshelf_upload(abs_config, prepared.files, task)

        logger.info(
            "Task %s: uploaded %d file(s) to Audiobookshelf",
            task.task_id,
            len(prepared.files),
        )

        destination: Path | None
        if len(prepared.files) == 1:
            destination = prepared.files[0].parent
        else:
            try:
                destination = Path(
                    os.path.commonpath([str(p.parent) for p in prepared.files])
                )
            except ValueError:
                destination = (
                    prepared.files[0].parent if prepared.files else None
                )

        script_context = CustomScriptContext(
            task=task,
            phase="post_upload",
            output_mode=AUDIOBOOKSHELF_OUTPUT_MODE,
            destination=destination,
            final_paths=prepared.files,
            output_details={
                "audiobookshelf": {
                    "base_url": abs_config.base_url,
                    "library_id": abs_config.library_id,
                    "folder_id": abs_config.folder_id,
                }
            },
        )
        if not maybe_run_custom_script(
            script_context, status_callback=status_callback
        ):
            return None

        message = f"Uploaded to {AUDIOBOOKSHELF_DISPLAY_NAME}"
        if len(prepared.files) > 1:
            message = f"Uploaded to {AUDIOBOOKSHELF_DISPLAY_NAME} ({len(prepared.files)} files)"
        status_callback("complete", message)
        success = True
        output_path = f"audiobookshelf://{task.task_id}"

    except AudiobookshelfError as e:
        logger.warning(
            "Task %s: Audiobookshelf upload failed: %s", task.task_id, e
        )
        status_callback("error", str(e))
        return None
    except (OSError, TypeError, ValueError) as e:
        logger.error_trace(
            "Task %s: unexpected error uploading to Audiobookshelf: %s",
            task.task_id,
            e,
        )
        status_callback(
            "error", f"{AUDIOBOOKSHELF_DISPLAY_NAME} upload failed: {e}"
        )
        return None
    else:
        return output_path
    finally:
        cleanup_output_staging(
            prepared.output_plan,
            prepared.working_path,
            task,
            prepared.cleanup_paths,
        )
        if preserve_source_on_failure and success:
            safe_cleanup_path(temp_file, task)


@register_output(
    AUDIOBOOKSHELF_OUTPUT_MODE,
    supports_task=_supports_audiobookshelf,
    priority=10,
)
def process_audiobookshelf_output(
    temp_file: Path,
    task: DownloadTask,
    cancel_flag: Event,
    status_callback: StatusCallback,
    *,
    preserve_source_on_failure: bool = False,
) -> str | None:
    """Process a completed audiobook download through the Audiobookshelf output."""
    return _post_process_audiobookshelf(
        temp_file,
        task,
        cancel_flag,
        status_callback,
        preserve_source_on_failure=preserve_source_on_failure,
    )

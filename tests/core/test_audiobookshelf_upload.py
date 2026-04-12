from unittest.mock import MagicMock, patch

from shelfmark.download.outputs.audiobookshelf import (
    AudiobookshelfConfig,
    _StreamingMultipart,
    audiobookshelf_upload,
)


def _abs_config() -> AudiobookshelfConfig:
    return AudiobookshelfConfig(
        base_url="http://audiobookshelf:13378",
        api_token="test-token-123",
        library_id="lib_abc",
        folder_id="fol_xyz",
    )


def test_audiobookshelf_upload_sends_correct_endpoint_and_headers(tmp_path):
    file_path = tmp_path / "chapter1.mp3"
    file_path.write_bytes(b"audio-content")
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None

    task = MagicMock()
    task.title = "My Audiobook"
    task.author = "Author Name"
    task.series_name = "The Series"

    with patch(
        "shelfmark.download.outputs.audiobookshelf.requests.Session"
    ) as mock_session_cls:
        mock_session = mock_session_cls.return_value
        mock_session.send.return_value = response
        mock_session.prepare_request.side_effect = lambda req: req

        audiobookshelf_upload(_abs_config(), [file_path], task)

    prepared_req = mock_session.prepare_request.call_args[0][0]
    assert prepared_req.url == "http://audiobookshelf:13378/api/upload"
    assert prepared_req.headers["Authorization"] == "Bearer test-token-123"
    assert "multipart/form-data" in prepared_req.headers["Content-Type"]


def test_audiobookshelf_upload_sends_metadata_and_files(tmp_path):
    file1 = tmp_path / "chapter1.mp3"
    file1.write_bytes(b"audio1")
    file2 = tmp_path / "chapter2.mp3"
    file2.write_bytes(b"audio2")
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None

    task = MagicMock()
    task.title = "My Audiobook"
    task.author = "Author Name"
    task.series_name = None

    with patch(
        "shelfmark.download.outputs.audiobookshelf.requests.Session"
    ) as mock_session_cls:
        mock_session = mock_session_cls.return_value
        mock_session.send.return_value = response
        mock_session.prepare_request.side_effect = lambda req: req

        audiobookshelf_upload(_abs_config(), [file1, file2], task)

    prepared_req = mock_session.prepare_request.call_args[0][0]
    body = prepared_req.data
    assert isinstance(body, _StreamingMultipart)

    # Collect the full body to verify content
    raw = b"".join(body)
    assert b'name="title"' in raw
    assert b"My Audiobook" in raw
    assert b'name="author"' in raw
    assert b"Author Name" in raw
    assert b'name="library"' in raw
    assert b"lib_abc" in raw
    assert b'name="folder"' in raw
    assert b"fol_xyz" in raw
    assert b"series" not in raw
    assert b'filename="chapter1.mp3"' in raw
    assert b'filename="chapter2.mp3"' in raw
    assert b"audio1" in raw
    assert b"audio2" in raw


def test_audiobookshelf_upload_uses_correct_url(tmp_path):
    file_path = tmp_path / "book.m4b"
    file_path.write_bytes(b"content")
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None

    task = MagicMock()
    task.title = "Title"
    task.author = None
    task.series_name = None

    with patch(
        "shelfmark.download.outputs.audiobookshelf.requests.Session"
    ) as mock_session_cls:
        mock_session = mock_session_cls.return_value
        mock_session.send.return_value = response
        mock_session.prepare_request.side_effect = lambda req: req

        audiobookshelf_upload(_abs_config(), [file_path], task)

    prepared_req = mock_session.prepare_request.call_args[0][0]
    assert prepared_req.url == "http://audiobookshelf:13378/api/upload"


def test_streaming_multipart_content_length_matches(tmp_path):
    file1 = tmp_path / "a.mp3"
    file1.write_bytes(b"x" * 1000)
    file2 = tmp_path / "b.mp3"
    file2.write_bytes(b"y" * 500)

    body = _StreamingMultipart(
        fields={"title": "Test", "library": "lib1"},
        files=[("0", file1), ("1", file2)],
        boundary="testboundary",
    )

    streamed = b"".join(body)
    assert len(streamed) == body.content_length

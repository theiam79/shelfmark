from unittest.mock import MagicMock, patch

from shelfmark.download.outputs.audiobookshelf import AudiobookshelfConfig, audiobookshelf_upload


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
        "shelfmark.download.outputs.audiobookshelf.requests.post",
        return_value=response,
    ) as mock_post:
        audiobookshelf_upload(_abs_config(), [file_path], task)

    assert mock_post.call_count == 1
    _, kwargs = mock_post.call_args
    assert kwargs["headers"] == {"Authorization": "Bearer test-token-123"}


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
        "shelfmark.download.outputs.audiobookshelf.requests.post",
        return_value=response,
    ) as mock_post:
        audiobookshelf_upload(_abs_config(), [file1, file2], task)

    _, kwargs = mock_post.call_args
    assert kwargs["data"]["title"] == "My Audiobook"
    assert kwargs["data"]["author"] == "Author Name"
    assert kwargs["data"]["library"] == "lib_abc"
    assert kwargs["data"]["folder"] == "fol_xyz"
    assert "series" not in kwargs["data"]

    file_fields = kwargs["files"]
    assert len(file_fields) == 2
    assert file_fields[0][0] == "0"
    assert file_fields[0][1][0] == "chapter1.mp3"
    assert file_fields[1][0] == "1"
    assert file_fields[1][1][0] == "chapter2.mp3"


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
        "shelfmark.download.outputs.audiobookshelf.requests.post",
        return_value=response,
    ) as mock_post:
        audiobookshelf_upload(_abs_config(), [file_path], task)

    args, _ = mock_post.call_args
    assert args[0] == "http://audiobookshelf:13378/api/upload"

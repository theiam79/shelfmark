"""Tests for per-user Audiobookshelf library/folder support."""

from shelfmark.download.outputs.audiobookshelf import build_audiobookshelf_config


class TestBuildAudiobookshelfConfigWithOverrides:
    """build_audiobookshelf_config should resolve per-user library/folder via config."""

    BASE_SETTINGS = {
        "AUDIOBOOKSHELF_HOST": "http://audiobookshelf:13378",
        "AUDIOBOOKSHELF_API_TOKEN": "test-token",
        "AUDIOBOOKSHELF_LIBRARY_ID": "lib_global",
        "AUDIOBOOKSHELF_FOLDER_ID": "fol_global",
    }

    def test_global_config_without_user_context(self):
        config = build_audiobookshelf_config(self.BASE_SETTINGS)
        assert config.library_id == "lib_global"
        assert config.folder_id == "fol_global"

    def test_override_library_and_folder_with_user_context(self, monkeypatch):
        def fake_get(key, default=None, user_id=None):
            if user_id == 7 and key == "AUDIOBOOKSHELF_LIBRARY_ID":
                return "lib_user7"
            if user_id == 7 and key == "AUDIOBOOKSHELF_FOLDER_ID":
                return "fol_user7"
            return default

        monkeypatch.setattr(
            "shelfmark.download.outputs.audiobookshelf.core_config.config.get",
            fake_get,
        )
        config = build_audiobookshelf_config(self.BASE_SETTINGS, user_id=7)
        assert config.library_id == "lib_user7"
        assert config.folder_id == "fol_user7"

    def test_override_library_only(self, monkeypatch):
        def fake_get(key, default=None, user_id=None):
            if user_id == 7 and key == "AUDIOBOOKSHELF_LIBRARY_ID":
                return "lib_user7"
            return default

        monkeypatch.setattr(
            "shelfmark.download.outputs.audiobookshelf.core_config.config.get",
            fake_get,
        )
        config = build_audiobookshelf_config(self.BASE_SETTINGS, user_id=7)
        assert config.library_id == "lib_user7"
        assert config.folder_id == "fol_global"  # falls back to global

    def test_override_folder_only(self, monkeypatch):
        def fake_get(key, default=None, user_id=None):
            if user_id == 7 and key == "AUDIOBOOKSHELF_FOLDER_ID":
                return "fol_user7"
            return default

        monkeypatch.setattr(
            "shelfmark.download.outputs.audiobookshelf.core_config.config.get",
            fake_get,
        )
        config = build_audiobookshelf_config(self.BASE_SETTINGS, user_id=7)
        assert config.library_id == "lib_global"  # falls back to global
        assert config.folder_id == "fol_user7"

    def test_none_user_context_uses_global(self):
        config = build_audiobookshelf_config(self.BASE_SETTINGS, user_id=None)
        assert config.library_id == "lib_global"
        assert config.folder_id == "fol_global"

    def test_auth_fields_remain_global(self, monkeypatch):
        """Only library/folder should be resolved with user context."""

        def fake_get(key, default=None, user_id=None):
            if user_id == 7 and key == "AUDIOBOOKSHELF_LIBRARY_ID":
                return "lib_user7"
            if user_id == 7 and key == "AUDIOBOOKSHELF_FOLDER_ID":
                return "fol_user7"
            return default

        monkeypatch.setattr(
            "shelfmark.download.outputs.audiobookshelf.core_config.config.get",
            fake_get,
        )
        config = build_audiobookshelf_config(self.BASE_SETTINGS, user_id=7)
        assert config.base_url == "http://audiobookshelf:13378"
        assert config.api_token == "test-token"
        assert config.library_id == "lib_user7"

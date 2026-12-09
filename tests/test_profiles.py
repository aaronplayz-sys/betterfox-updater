"""
Tests for custom (manually added) profiles and profile-lock detection.

These use pytest's tmp_path so nothing touches a real Firefox profile or the
real config.json.
"""
import os
import sys

import pytest

import update_betterfox as ub


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    """An isolated app directory, with auto-detected profiles stubbed out."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    monkeypatch.setattr(ub, "_get_detected_profiles", lambda: [])
    return str(app_dir)


def make_profile(parent, name="profile"):
    folder = parent / name
    folder.mkdir()
    (folder / "prefs.js").write_text('user_pref("a.b", true);\n')
    return str(folder)


# --- validate_profile_folder -------------------------------------------------

def test_validate_accepts_folder_with_prefs_js(tmp_path):
    assert ub.validate_profile_folder(make_profile(tmp_path))[0] is True


def test_validate_rejects_missing_folder(tmp_path):
    ok, message = ub.validate_profile_folder(str(tmp_path / "nope"))
    assert not ok and "doesn't exist" in message


def test_validate_rejects_folder_without_prefs_js(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    ok, message = ub.validate_profile_folder(str(empty))
    assert not ok and "prefs.js" in message


def test_validate_explains_profiles_root_mistake(tmp_path):
    root = tmp_path / "Profiles"
    root.mkdir()
    make_profile(root, "abc.default")
    ok, message = ub.validate_profile_folder(str(root))
    assert not ok and "inside" in message


# --- add / remove / list ---------------------------------------------------

def test_add_then_list_custom_profile(tmp_path, base_dir):
    path = make_profile(tmp_path, "waterfox-profile")
    ok, name = ub.add_custom_profile(base_dir, path)
    assert ok and name == "waterfox-profile"

    profiles = ub.get_all_profiles(base_dir)
    assert len(profiles) == 1
    assert profiles[0]["custom"] is True
    assert profiles[0]["missing"] is False
    assert profiles[0]["is_default"] is False


def test_add_rejects_duplicate(tmp_path, base_dir):
    path = make_profile(tmp_path)
    assert ub.add_custom_profile(base_dir, path)[0] is True
    ok, message = ub.add_custom_profile(base_dir, path)
    assert not ok and "already" in message


def test_add_makes_names_unique(tmp_path, base_dir):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    a = make_profile(tmp_path / "x", "profile")
    b = make_profile(tmp_path / "y", "profile")
    assert ub.add_custom_profile(base_dir, a) == (True, "profile")
    assert ub.add_custom_profile(base_dir, b) == (True, "profile (2)")


def test_add_invalid_folder_changes_nothing(tmp_path, base_dir):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ub.add_custom_profile(base_dir, str(empty))[0] is False
    assert ub.get_all_profiles(base_dir) == []


def test_remove_custom_profile_keeps_folder(tmp_path, base_dir):
    path = make_profile(tmp_path)
    ub.add_custom_profile(base_dir, path)
    assert ub.remove_custom_profile(base_dir, path) is True
    assert ub.get_all_profiles(base_dir) == []
    assert os.path.exists(os.path.join(path, "prefs.js"))  # never deleted


def test_remove_unknown_profile_returns_false(tmp_path, base_dir):
    assert ub.remove_custom_profile(base_dir, str(tmp_path / "nothing")) is False


def test_missing_custom_profile_is_flagged_not_dropped(tmp_path, base_dir):
    path = make_profile(tmp_path)
    ub.add_custom_profile(base_dir, path)
    (tmp_path / "profile" / "prefs.js").unlink()
    (tmp_path / "profile").rmdir()
    profile = ub.get_all_profiles(base_dir)[0]
    assert profile["missing"] is True


def test_detected_profiles_come_before_custom(tmp_path, base_dir, monkeypatch):
    monkeypatch.setattr(
        ub, "_get_detected_profiles",
        lambda: [{"name": "default-release", "path": str(tmp_path / "d"), "is_default": True}],
    )
    ub.add_custom_profile(base_dir, make_profile(tmp_path, "portable"))
    names = [p["name"] for p in ub.get_all_profiles(base_dir)]
    assert names == ["default-release", "portable"]


def test_default_config_list_is_not_shared_between_calls(tmp_path, base_dir):
    ub.add_custom_profile(base_dir, make_profile(tmp_path))
    # A fresh base dir must not inherit the previous one's custom profiles
    other = tmp_path / "other_app"
    other.mkdir()
    assert ub.get_all_profiles(str(other)) == []


# --- prepare_update guard ----------------------------------------------------

def test_prepare_update_refuses_missing_profile_folder(tmp_path):
    assert ub.prepare_update(profile_path=str(tmp_path / "gone")) is None


# --- is_profile_in_use --------------------------------------------------------

def test_profile_without_lock_is_not_in_use(tmp_path):
    assert ub.is_profile_in_use(make_profile(tmp_path)) is False


@pytest.mark.skipif(sys.platform == "win32", reason="lock symlink is a Unix mechanism")
def test_live_lock_symlink_means_in_use(tmp_path):
    path = make_profile(tmp_path)
    os.symlink(f"127.0.0.1:+{os.getpid()}", os.path.join(path, "lock"))
    assert ub.is_profile_in_use(path) is True


@pytest.mark.skipif(sys.platform == "win32", reason="lock symlink is a Unix mechanism")
def test_stale_lock_symlink_is_ignored_when_pid_is_dead(tmp_path):
    pytest.importorskip("psutil")
    path = make_profile(tmp_path)
    os.symlink("127.0.0.1:+999999999", os.path.join(path, "lock"))
    assert ub.is_profile_in_use(path) is False


# --- Linux Firefox base directory lookup -----------------------------------

def _make_base(path):
    path.mkdir(parents=True)
    (path / "profiles.ini").write_text("[General]\n")
    return str(path)


def test_linux_base_finds_xdg_location(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    expected = _make_base(tmp_path / ".config" / "mozilla" / "firefox")
    assert ub._get_linux_firefox_base() == expected


def test_linux_base_prefers_xdg_over_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    _make_base(tmp_path / ".mozilla" / "firefox")
    expected = _make_base(tmp_path / ".config" / "mozilla" / "firefox")
    assert ub._get_linux_firefox_base() == expected


def test_linux_base_falls_back_to_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    expected = _make_base(tmp_path / ".mozilla" / "firefox")
    assert ub._get_linux_firefox_base() == expected


def test_linux_base_respects_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    custom = tmp_path / "custom-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(custom))
    expected = _make_base(custom / "mozilla" / "firefox")
    assert ub._get_linux_firefox_base() == expected


def test_linux_base_none_when_nothing_exists(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert ub._get_linux_firefox_base() is None
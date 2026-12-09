import os
import platform
import configparser
import requests
import shutil
import subprocess
import sys
import glob
import json
import re
import tempfile
from datetime import datetime, timedelta

try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

try:
    import winreg
    WINREG_AVAILABLE = True
except ImportError:
    WINREG_AVAILABLE = False  # Non-Windows

BETTERFOX_URL     = "https://raw.githubusercontent.com/yokoffing/Betterfox/main/user.js"
OVERRIDE_BASE_URL   = "https://raw.githubusercontent.com/aaronplayz-sys/betterfox-updater/main/"
BETTERFOX_API       = "https://api.github.com/repos/yokoffing/Betterfox/releases/latest"
STARTUP_APP_NAME    = "BetterfoxUpdater"
STARTUP_REG_KEY     = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RELEASES_API    = "https://api.github.com/repos/aaronplayz-sys/betterfox-updater/releases/latest"
CONFIG_FILE         = "config.json"
MAX_BACKUPS       = 5  # How many timestamped backups to keep per profile


# ---------------------------------------------------------------------------
# Atomic file writes
# ---------------------------------------------------------------------------

def _atomic_write(path: str, content: str, encoding: str = "utf-8") -> None:
    """Writes content to path without ever leaving a partially-written file
    on disk, even if the process is killed or the machine loses power mid-write.

    Writes to a temp file in the same directory as the target (so the final
    os.replace() is guaranteed to be on the same filesystem, which is what
    makes it atomic), flushes and fsyncs to force the data out of OS buffers
    onto disk, then atomically swaps it into place. The file that exists at
    `path` after this call is always either the complete old version or the
    complete new version — never a half-written mix of both.

    Same-directory temp file also matters for os.replace()'s atomicity
    guarantee: a replace across different filesystems/drives is not atomic.
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp_", suffix=".swap")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        # Clean up the temp file if anything went wrong before the swap —
        # the original file at `path` is untouched either way.
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def get_base_path() -> str:
    """Finds the writable directory next to the running executable.

    Under a normal frozen build or dev script, this is simply the directory
    containing the executable/script. Under an AppImage, sys.executable
    resolves to a path inside the read-only squashfs mount
    (/tmp/.mount_XXXXXX/...), so config.json and override files can never be
    written there. AppImage sets the APPIMAGE environment variable to the
    real, writable location of the .AppImage file on disk — use that instead
    when present.
    """
    appimage_path = os.environ.get("APPIMAGE")
    if appimage_path:
        return os.path.dirname(os.path.abspath(appimage_path))
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _linux_firefox_candidates() -> list[str]:
    """Possible Firefox base directories on Linux, most likely first."""
    xdg_config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return [
        os.path.join(xdg_config, "mozilla", "firefox"),                         # XDG (Firefox 147+)
        os.path.expanduser("~/.mozilla/firefox"),                               # Traditional
        os.path.expanduser("~/snap/firefox/common/.mozilla/firefox"),           # Ubuntu Snap
        os.path.expanduser("~/.var/app/org.mozilla.firefox/.mozilla/firefox"),  # Flatpak
    ]


def _get_linux_firefox_base() -> str | None:
    """Finds the Firefox base directory on Linux, checking XDG, Snap and Flatpak paths.

    Firefox 147 moved Linux profiles from ~/.mozilla to ~/.config/mozilla
    (XDG Base Directory spec), so the XDG location is checked first.
    """
    candidates = _linux_firefox_candidates()
    for path in candidates:
        if os.path.exists(os.path.join(path, "profiles.ini")):
            print(f"  [profile] Found Firefox at: {path}")
            return path

    print("profiles.ini not found in any known location. Checked:")
    for path in candidates:
        print(f"  {path}")
    return None


def get_firefox_profile_path() -> str | None:
    """Finds the 'default-release' profile path based on the OS."""
    system = platform.system()
    if system == "Windows":
        base_path = os.path.expandvars(r"%APPDATA%\Mozilla\Firefox")
    elif system == "Darwin":
        base_path = os.path.expanduser("~/Library/Application Support/Firefox")
    else:
        base_path = _get_linux_firefox_base()

    if not base_path:
        return None

    ini_path = os.path.join(base_path, "profiles.ini")
    if not os.path.exists(ini_path):
        print("profiles.ini not found. Is Firefox installed?")
        return None

    config = configparser.ConfigParser()
    config.read(ini_path, encoding="utf-8")

    profile_path = None

    # Primary: named 'default-release'
    for section in config.sections():
        if section.startswith("Profile"):
            if config.get(section, "Name", fallback="") == "default-release":
                path = config.get(section, "Path")
                is_relative = config.get(section, "IsRelative", fallback="1")
                profile_path = os.path.join(base_path, path) if is_relative == "1" else path
                break

    # Fallback: Default=1 flag
    if not profile_path:
        for section in config.sections():
            if section.startswith("Profile"):
                if config.get(section, "Default", fallback="0") == "1":
                    path = config.get(section, "Path")
                    is_relative = config.get(section, "IsRelative", fallback="1")
                    profile_path = os.path.join(base_path, path) if is_relative == "1" else path
                    break

    return profile_path


def _get_detected_profiles() -> list[dict]:
    """Returns the Firefox profiles listed in profiles.ini as a list of
    {name, path, is_default} dicts.

    Sorted with the default profile first, then alphabetically by name.
    """
    system = platform.system()
    if system == "Windows":
        base_path = os.path.expandvars(r"%APPDATA%\Mozilla\Firefox")
    elif system == "Darwin":
        base_path = os.path.expanduser("~/Library/Application Support/Firefox")
    else:
        base_path = _get_linux_firefox_base()

    if not base_path:
        return []

    ini_path = os.path.join(base_path, "profiles.ini")
    if not os.path.exists(ini_path):
        return []

    config = configparser.ConfigParser()
    config.read(ini_path, encoding="utf-8")

    profiles = []
    for section in config.sections():
        if not section.startswith("Profile"):
            continue
        name = config.get(section, "Name", fallback="")
        path = config.get(section, "Path", fallback="")
        if not name or not path:
            continue
        is_relative  = config.get(section, "IsRelative", fallback="1")
        is_default   = (
            config.get(section, "Default", fallback="0") == "1"
            or name == "default-release"
        )
        full_path = os.path.join(base_path, path) if is_relative == "1" else path
        profiles.append({"name": name, "path": full_path, "is_default": is_default})

    # Default profile first, then alphabetical
    profiles.sort(key=lambda p: (not p["is_default"], p["name"]))
    return profiles


# ---------------------------------------------------------------------------
# Custom profiles (Firefox Portable, forks, anything profiles.ini doesn't list)
# ---------------------------------------------------------------------------

def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def validate_profile_folder(path: str) -> tuple[bool, str]:
    """Checks that path looks like a Firefox-style profile folder.

    Returns (ok, message). The message explains what's wrong when ok is False.
    A real profile always contains prefs.js once the browser has run once.
    """
    if not path or not os.path.isdir(path):
        return False, "That folder doesn't exist."

    if os.path.exists(os.path.join(path, "prefs.js")):
        return True, ""

    # Common mistake: picking the folder that *holds* profiles, not one profile
    try:
        holds_profiles = os.path.exists(os.path.join(path, "profiles.ini")) or any(
            os.path.exists(os.path.join(path, name, "prefs.js"))
            for name in os.listdir(path)
        )
    except OSError:
        holds_profiles = False
    if holds_profiles:
        return False, (
            "This folder contains profiles but isn't a profile itself. "
            "Choose one of the folders inside it."
        )

    return False, (
        "No prefs.js found in this folder, so it doesn't look like a profile yet.\n\n"
        "If the browser has never been run, start it once and close it. "
        "Firefox Portable keeps its profile in a Data\\profile folder."
    )


def _get_custom_profiles(base_dir: str) -> list[dict]:
    """Returns the manually added profiles from config.json."""
    profiles = []
    for entry in load_config(base_dir).get("custom_profiles") or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        path = entry["path"]
        profiles.append({
            "name":       entry.get("name") or os.path.basename(path.rstrip("\\/")) or path,
            "path":       path,
            "is_default": False,
            "custom":     True,
            "missing":    not os.path.isdir(path),
        })
    return profiles


def get_all_profiles(base_dir: str | None = None) -> list[dict]:
    """Returns every known profile: those detected from profiles.ini first
    (default profile first), then manually added custom profiles.

    Each entry is a dict with name, path, is_default. Custom entries also
    carry custom=True and missing=True if the folder no longer exists
    (for example an unplugged USB drive).
    """
    base_dir = base_dir or get_base_path()
    return _get_detected_profiles() + _get_custom_profiles(base_dir)


def add_custom_profile(base_dir: str, path: str, name: str | None = None) -> tuple[bool, str]:
    """Validates and saves a custom profile folder. Returns (ok, message)."""
    ok, message = validate_profile_folder(path)
    if not ok:
        return False, message

    full_path = os.path.abspath(path)
    existing  = get_all_profiles(base_dir)

    if _norm_path(full_path) in {_norm_path(p["path"]) for p in existing}:
        return False, "That profile is already in the list."

    # Keep names unique so the picker can tell entries apart
    taken  = {p["name"] for p in existing}
    base   = name or os.path.basename(full_path.rstrip("\\/")) or full_path
    unique = base
    n = 2
    while unique in taken:
        unique = f"{base} ({n})"
        n += 1

    config = load_config(base_dir)
    customs = list(config.get("custom_profiles") or [])
    customs.append({"name": unique, "path": full_path})
    config["custom_profiles"] = customs
    save_config(base_dir, config)
    return True, unique


def remove_custom_profile(base_dir: str, path: str) -> bool:
    """Removes a custom profile from config.json. Never touches the folder
    itself. Returns True if an entry was removed."""
    config  = load_config(base_dir)
    customs = list(config.get("custom_profiles") or [])
    kept = [
        e for e in customs
        if not (isinstance(e, dict) and e.get("path") and _norm_path(e["path"]) == _norm_path(path))
    ]
    if len(kept) == len(customs):
        return False
    config["custom_profiles"] = kept
    save_config(base_dir, config)
    return True


# ---------------------------------------------------------------------------
# Firefox process detection
# ---------------------------------------------------------------------------

def is_firefox_running() -> bool:
    """Returns True if a Firefox process is currently running."""
    if not PSUTIL_AVAILABLE:
        return False
    for proc in psutil.process_iter(["name"]):
        try:
            if "firefox" in proc.info["name"].lower():
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return False


def is_profile_in_use(profile_path: str) -> bool:
    """Returns True if a browser appears to have this profile open.

    is_firefox_running() only matches processes named "firefox", so it misses
    forks (Waterfox, LibreWolf, Zen...) and portable builds under another name.
    Firefox-based browsers all hold a lock inside the profile folder while
    running, which works regardless of the executable's name:
      - Linux/macOS: a "lock" symlink whose target ends in "+<pid>"
      - Windows: parent.lock is held open, so it can't be opened while in use
    """
    lock = os.path.join(profile_path, "lock")
    if os.path.lexists(lock):
        try:
            match = re.search(r"\+(\d+)$", os.readlink(lock))
            if match and PSUTIL_AVAILABLE:
                return psutil.pid_exists(int(match.group(1)))  # ignores stale locks
        except OSError:
            pass
        return True

    parent_lock = os.path.join(profile_path, "parent.lock")
    if os.path.exists(parent_lock):
        try:
            open(parent_lock, "a").close()
        except OSError:
            return True
    return False


# ---------------------------------------------------------------------------
# Backup management
# ---------------------------------------------------------------------------

def _backup_glob(target_file: str) -> list[str]:
    """Returns all timestamped backups for a given user.js, sorted oldest first."""
    return sorted(glob.glob(target_file + ".backup.*"))


def create_backup(target_file: str) -> str | None:
    """Creates a timestamped backup and prunes old ones beyond MAX_BACKUPS."""
    if not os.path.exists(target_file):
        return None

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = f"{target_file}.backup.{timestamp}"
    shutil.copy2(target_file, backup_path)
    print(f"Backup created: {os.path.basename(backup_path)}")

    existing = _backup_glob(target_file)
    while len(existing) > MAX_BACKUPS:
        oldest = existing.pop(0)
        os.remove(oldest)
        print(f"Pruned old backup: {os.path.basename(oldest)}")

    return backup_path


def list_backups(profile_path: str) -> list[str]:
    """Returns timestamped backup paths for this profile's user.js, newest first."""
    target_file = os.path.join(profile_path, "user.js")
    return list(reversed(_backup_glob(target_file)))


def restore_backup(backup_path: str, profile_path: str) -> bool:
    """Overwrites user.js with the contents of backup_path. Returns True on success."""
    target_file = os.path.join(profile_path, "user.js")
    try:
        shutil.copy2(backup_path, target_file)
        print(f"Restored: {os.path.basename(backup_path)} → user.js")
        return True
    except OSError as e:
        print(f"[error] Restore failed: {e}")
        return False


# ---------------------------------------------------------------------------
# Hardware detection
# ---------------------------------------------------------------------------

def _detect_windows_gpu() -> str | None:
    """Returns a hardware override filename based on the detected Windows GPU."""
    try:
        result = subprocess.run(
            ['powershell', '-Command',
             'Get-WmiObject Win32_VideoController | Select-Object -ExpandProperty Name'],
            capture_output=True, text=True, timeout=10
        )
        name = result.stdout.upper()
        if 'NVIDIA' in name:
            return 'nvidia-overrides.js'
        if 'AMD' in name or 'RADEON' in name:
            return 'amd-overrides.js'
        if 'INTEL' in name:
            return 'intel-gpu-overrides.js'
    except Exception as e:
        print(f"  [warn]  GPU detection failed: {e}")
    return None


def _detect_linux_gpu() -> str | None:
    """Returns a hardware override filename based on the detected Linux GPU."""
    try:
        result = subprocess.run(
            ['lspci'], capture_output=True, text=True, timeout=10
        )
        for line in result.stdout.upper().splitlines():
            if 'VGA' in line or '3D CONTROLLER' in line or 'DISPLAY' in line:
                if 'NVIDIA' in line:
                    return 'nvidia-overrides.js'
                if 'AMD' in line or 'RADEON' in line or 'ATI' in line:
                    return 'amd-overrides.js'
                if 'INTEL' in line:
                    return 'intel-gpu-overrides.js'
    except FileNotFoundError:
        print("  [warn]  lspci not found — install pciutils for GPU detection.")
    except Exception as e:
        print(f"  [warn]  GPU detection failed: {e}")
    return None


def get_hardware_override_filename() -> str | None:
    """Detects the current GPU/CPU and returns the appropriate override filename.

    macOS uses platform.machine() to distinguish Apple Silicon from Intel.
    Windows queries Win32_VideoController via PowerShell.
    Linux parses lspci output (requires pciutils).
    Returns None if detection fails or hardware is unrecognized.
    """
    system = platform.system()

    if system == 'Darwin':
        # arm64 = Apple Silicon (M1/M2/M3+), x86_64 = Intel Mac
        return 'apple-silicon-overrides.js' if platform.machine() == 'arm64' else 'apple-intel-overrides.js'

    if system == 'Windows':
        return _detect_windows_gpu()

    if system == 'Linux':
        return _detect_linux_gpu()

    return None


# ---------------------------------------------------------------------------
# Migration — stale pref cleanup
# ---------------------------------------------------------------------------

def parse_pref_names(user_js_content: str) -> set[str]:
    """Extracts all pref names from a user.js content string."""
    return set(re.findall(r'user_pref\("([^"]+)"', user_js_content))


def parse_prefs(user_js_content: str) -> dict[str, str]:
    """Extracts all pref name→value pairs from a user.js content string."""
    return dict(re.findall(r'user_pref\("([^"]+)",\s*([^)]+)\)', user_js_content))


def diff_prefs(old_content: str, new_content: str) -> dict:
    """Compares two user.js content strings and returns a diff summary.

    Returns a dict with keys:
        added   — prefs in new but not old
        removed — prefs in old but not new
        changed — prefs in both but with a different value
    """
    old = parse_prefs(old_content)
    new = parse_prefs(new_content)

    old_keys = set(old)
    new_keys = set(new)

    return {
        "added":   {k: new[k] for k in new_keys - old_keys},
        "removed": {k: old[k] for k in old_keys - new_keys},
        "changed": {
            k: {"old": old[k], "new": new[k]}
            for k in old_keys & new_keys
            if old[k] != new[k]
        },
    }


def print_diff_summary(diff: dict) -> None:
    """Prints a human-readable diff summary to stdout."""
    added   = len(diff["added"])
    removed = len(diff["removed"])
    changed = len(diff["changed"])

    if not any([added, removed, changed]):
        print("No pref changes detected.")
        return

    print("── Pref changes ──────────────────")
    if added:
        print(f"  + {added} pref{'s' if added != 1 else ''} added")
    if changed:
        print(f"  ~ {changed} pref{'s' if changed != 1 else ''} changed")
    if removed:
        print(f"  - {removed} pref{'s' if removed != 1 else ''} removed")
    print("──────────────────────────────────")


def clean_stale_prefs(old_content: str, new_content: str, profile_path: str) -> None:
    """Removes from prefs.js any prefs that existed in the old user.js but not the new one.

    Firefox writes user.js values into prefs.js on startup but never removes them
    when prefs are dropped from user.js. This function performs that cleanup so
    removed prefs actually revert to Firefox defaults rather than lingering silently.
    """
    removed = parse_pref_names(old_content) - parse_pref_names(new_content)

    if not removed:
        print("Migration: no removed prefs to clean up.")
        return

    print(f"Migration: {len(removed)} pref(s) removed in this update.")

    prefs_js_path = os.path.join(profile_path, "prefs.js")
    if not os.path.exists(prefs_js_path):
        print("  [warn]  prefs.js not found, skipping cleanup.")
        return

    with open(prefs_js_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    cleaned_lines = []
    cleaned_count = 0
    for line in lines:
        match = re.match(r'\s*user_pref\("([^"]+)"', line)
        if match and match.group(1) in removed:
            print(f"  [removed] {match.group(1)}")
            cleaned_count += 1
        else:
            cleaned_lines.append(line)

    if cleaned_count > 0:
        # Guard: if Firefox is running it will overwrite prefs.js on next save,
        # undoing the cleanup entirely. Skip the write and tell the user explicitly.
        if is_firefox_running() or is_profile_in_use(profile_path):
            print(f"  [warn]  {cleaned_count} stale pref(s) found but the browser is running.")
            print("          Close it and sync again to complete the migration.")
            return

        shutil.copy2(prefs_js_path, prefs_js_path + ".backup")
        _atomic_write(prefs_js_path, "".join(cleaned_lines))
        print(f"  Cleaned {cleaned_count} stale pref(s) from prefs.js. (prefs.js.backup created)")
    else:
        print("  No stale prefs found in prefs.js.")


# ---------------------------------------------------------------------------
# Version tracking
# ---------------------------------------------------------------------------

def get_latest_version() -> str | None:
    """Returns the latest Betterfox release tag from the GitHub Releases API.

    Betterfox does not embed a version number in user.js itself, so the
    Releases API is the authoritative source. Returns a clean string like
    "133.0" (leading "v" stripped) or None on failure.
    """
    try:
        response = requests.get(BETTERFOX_API, timeout=10)
        if response.status_code == 200:
            tag = response.json().get("tag_name", "")
            return tag.lstrip("v") if tag else None
    except requests.exceptions.RequestException:
        pass
    return None


def get_installed_version(base_dir: str) -> str | None:
    """Reads the installed Betterfox version from config.json."""
    return load_config(base_dir).get("installed_betterfox_version")


def save_installed_version(base_dir: str, version: str) -> None:
    """Saves the installed Betterfox version into config.json after a successful sync."""
    config = load_config(base_dir)
    config["installed_betterfox_version"] = version
    save_config(base_dir, config)


def get_latest_app_version() -> str | None:
    """Returns the latest Betterfox Updater release tag from the GitHub Releases API."""
    try:
        response = requests.get(APP_RELEASES_API, timeout=10)
        if response.status_code == 200:
            tag = response.json().get("tag_name", "")
            return tag.lstrip("v") if tag else None
    except requests.exceptions.RequestException:
        pass
    return None


# ---------------------------------------------------------------------------
# Override loading
# ---------------------------------------------------------------------------

def fetch_override(filename: str, base_dir: str) -> str | None:
    """Returns override file content, downloading from the repo if not found locally."""
    local_path = os.path.join(base_dir, filename)

    if os.path.exists(local_path):
        with open(local_path, "r", encoding="utf-8") as f:
            print(f"  [local]  {filename}")
            return f.read()

    url = OVERRIDE_BASE_URL + filename
    print(f"  [local]  {filename} not found — downloading from repo...")
    try:
        response = requests.get(url, timeout=15)
    except requests.exceptions.Timeout:
        print(f"  [error]  Timed out downloading {filename}, skipping.")
        return None
    except requests.exceptions.ConnectionError:
        print(f"  [error]  Connection failed downloading {filename}, skipping.")
        return None

    if response.status_code == 200:
        file_content = response.text

        # Save to base_dir so the user can find and customise it
        try:
            with open(local_path, "w", encoding="utf-8") as f:
                f.write(file_content)
            print(f"  [repo]   {filename} downloaded and saved to {base_dir}")
        except OSError as e:
            print(f"  [warn]   {filename} downloaded but could not be saved: {e}")

        return file_content

    print(f"  [error]  {filename} not found in repo (HTTP {response.status_code}), skipping.")
    return None


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_CONFIG_DEFAULTS = {
    "_comments": {
        "first_run": (
            "Controls whether the welcome screen is shown on launch. "
            "Set to false after first use."
        ),
        "installed_betterfox_version": (
            "The Betterfox release version last synced by this app. "
            "Used for the version status display."
        ),
        "check_interval": (
            "How often to check for Betterfox updates while running in the system tray. "
            "Options: on_launch, daily, weekly, every_4_weeks. Default: weekly."
        ),
        "last_checked": (
            "ISO 8601 timestamp of the last background update check. "
            "Managed automatically — do not edit manually."
        ),
        "start_minimized": (
            "If true, the app launches directly to the system tray "
            "without showing the main window."
        ),
        "appearance_mode": (
            "App theme. Options: system, light, dark. Default: system. "
            "Use dark or light if your desktop's theme isn't detected."
        ),
        "custom_profiles": (
            "Profile folders added manually with the + button (Firefox Portable, "
            "forks such as Waterfox, etc.). Each entry is {name, path}. "
            "Removing one only removes it from this list; the folder is never deleted."
        ),
    },
    "first_run": True,
    "installed_betterfox_version": None,
    "check_interval": "weekly",
    "last_checked": None,
    "start_minimized": False,
    "custom_profiles": [],
}


def load_config(base_dir: str) -> dict:
    """Reads config.json and merges with defaults for any missing keys."""
    config_path = os.path.join(base_dir, CONFIG_FILE)
    config = dict(_CONFIG_DEFAULTS)
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config.update(json.load(f))
        except (OSError, json.JSONDecodeError):
            pass
    return config


def save_config(base_dir: str, config: dict) -> None:
    """Writes the config dict to config.json atomically — a crash or power
    loss mid-write can never leave a corrupted/truncated config.json."""
    config_path = os.path.join(base_dir, CONFIG_FILE)
    try:
        _atomic_write(config_path, json.dumps(config, indent=2))
    except OSError as e:
        print(f"  [warn]  Could not save config: {e}")


# ---------------------------------------------------------------------------
# Schedule helpers
# ---------------------------------------------------------------------------

_INTERVAL_DELTAS = {
    "daily":        timedelta(days=1),
    "weekly":       timedelta(weeks=1),
    "every_4_weeks": timedelta(weeks=4),
}


def is_check_due(base_dir: str) -> bool:
    """Returns True if a background update check should run now.

    Always returns False for "on_launch" since that interval only checks
    at startup. For all other intervals, compares last_checked against
    the configured delta.
    """
    config       = load_config(base_dir)
    interval     = config.get("check_interval", "weekly")
    last_checked = config.get("last_checked")

    if interval == "on_launch":
        return False

    if not last_checked:
        return True  # Never checked before

    try:
        last_dt = datetime.fromisoformat(last_checked)
    except ValueError:
        return True  # Malformed timestamp — check now

    delta = _INTERVAL_DELTAS.get(interval, timedelta(weeks=1))
    return datetime.now() - last_dt >= delta


def save_last_checked(base_dir: str) -> None:
    """Writes the current timestamp to config as the last check time."""
    config = load_config(base_dir)
    config["last_checked"] = datetime.now().isoformat()
    save_config(base_dir, config)


# ---------------------------------------------------------------------------
# Startup registration (Windows + Linux + macOS)
# ---------------------------------------------------------------------------

_SYSTEM = platform.system()
START_WITH_SYSTEM_SUPPORTED = _SYSTEM in ("Windows", "Linux", "Darwin")


def _get_startup_command() -> str:
    """Returns the executable command for autostart registration."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    return f'"{sys.executable}" "{app_path}"'


# --- Windows ---

def _set_start_with_system_windows(enabled: bool) -> bool:
    """Writes or removes the HKCU Run registry entry. No admin required."""
    if not WINREG_AVAILABLE:
        return False
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            STARTUP_REG_KEY,
            0,
            winreg.KEY_SET_VALUE,
        )
        if enabled:
            winreg.SetValueEx(key, STARTUP_APP_NAME, 0, winreg.REG_SZ, _get_startup_command())
        else:
            try:
                winreg.DeleteValue(key, STARTUP_APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception as e:
        print(f"  [warn]  Could not update startup registry: {e}")
        return False


def _get_start_with_system_windows() -> bool:
    if not WINREG_AVAILABLE:
        return False
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            STARTUP_REG_KEY,
            0,
            winreg.KEY_READ,
        )
        try:
            winreg.QueryValueEx(key, STARTUP_APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            winreg.CloseKey(key)
            return False
    except Exception:
        return False


# --- Linux (XDG autostart) ---

_AUTOSTART_DIR  = os.path.expanduser("~/.config/autostart")
_AUTOSTART_FILE = os.path.join(_AUTOSTART_DIR, "betterfox-updater.desktop")

_DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Name=Betterfox Updater
Exec={exec_cmd}
Comment=Automatically update Betterfox user.js for Firefox
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
"""


def _set_start_with_system_linux(enabled: bool) -> bool:
    """Writes or removes the XDG autostart .desktop file."""
    if enabled:
        try:
            os.makedirs(_AUTOSTART_DIR, exist_ok=True)
            with open(_AUTOSTART_FILE, "w", encoding="utf-8") as f:
                f.write(_DESKTOP_TEMPLATE.format(exec_cmd=_get_startup_command()))
            return True
        except OSError as e:
            print(f"  [warn]  Could not create autostart file: {e}")
            return False
    else:
        try:
            if os.path.exists(_AUTOSTART_FILE):
                os.remove(_AUTOSTART_FILE)
            return True
        except OSError as e:
            print(f"  [warn]  Could not remove autostart file: {e}")
            return False


def _get_start_with_system_linux() -> bool:
    return os.path.exists(_AUTOSTART_FILE)


# --- macOS (LaunchAgent plist) ---

_LAUNCHAGENTS_DIR  = os.path.expanduser("~/Library/LaunchAgents")
_LAUNCHAGENT_LABEL = "com.betterfox.updater"
_LAUNCHAGENT_FILE  = os.path.join(_LAUNCHAGENTS_DIR, f"{_LAUNCHAGENT_LABEL}.plist")

_PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
    "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{label}</string>
    <key>ProgramArguments</key>
    <array>
{args}
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <false/>
</dict>
</plist>
"""


def _get_plist_args() -> str:
    if getattr(sys, "frozen", False):
        return f"        <string>{sys.executable}</string>"
    app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    return (
        f"        <string>{sys.executable}</string>\n"
        f"        <string>{app_path}</string>"
    )


def _set_start_with_system_macos(enabled: bool) -> bool:
    """Writes or removes the LaunchAgent plist for macOS autostart."""
    if enabled:
        try:
            os.makedirs(_LAUNCHAGENTS_DIR, exist_ok=True)
            with open(_LAUNCHAGENT_FILE, "w", encoding="utf-8") as f:
                f.write(_PLIST_TEMPLATE.format(
                    label=_LAUNCHAGENT_LABEL,
                    args=_get_plist_args(),
                ))
            subprocess.run(
                ["launchctl", "load", _LAUNCHAGENT_FILE],
                capture_output=True, timeout=5,
            )
            return True
        except Exception as e:
            print(f"  [warn]  Could not create LaunchAgent: {e}")
            return False
    else:
        try:
            if os.path.exists(_LAUNCHAGENT_FILE):
                subprocess.run(
                    ["launchctl", "unload", _LAUNCHAGENT_FILE],
                    capture_output=True, timeout=5,
                )
                os.remove(_LAUNCHAGENT_FILE)
            return True
        except Exception as e:
            print(f"  [warn]  Could not remove LaunchAgent: {e}")
            return False


def _get_start_with_system_macos() -> bool:
    return os.path.exists(_LAUNCHAGENT_FILE)


# --- Linux application desktop entry (taskbar icon) ---

_APPLICATIONS_DIR = os.path.expanduser("~/.local/share/applications")
_DESKTOP_APP_FILE = os.path.join(_APPLICATIONS_DIR, "betterfox-updater.desktop")

_APP_DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Name=Betterfox Updater
Exec={exec_cmd}
Icon={icon_path}
Comment=Automatically update Betterfox user.js for Firefox
Categories=Utility;
StartupWMClass=Betterfoxupdater
"""


def install_linux_desktop_entry(icon_path: str) -> None:
    """Writes a .desktop file to ~/.local/share/applications/ for taskbar icon support."""
    if platform.system() != "Linux":
        return
    try:
        os.makedirs(_APPLICATIONS_DIR, exist_ok=True)
        with open(_DESKTOP_APP_FILE, "w", encoding="utf-8") as f:
            f.write(_APP_DESKTOP_TEMPLATE.format(
                exec_cmd=_get_startup_command(),
                icon_path=icon_path,
            ))
        subprocess.run(
            ["update-desktop-database", _APPLICATIONS_DIR],
            capture_output=True, timeout=5,
        )
    except Exception as e:
        print(f"  [warn]  Could not install desktop entry: {e}")


# --- Platform-agnostic wrappers (used by the GUI) ---

def set_start_with_system(enabled: bool) -> bool:
    """Registers or unregisters the app for system startup on the current platform."""
    if _SYSTEM == "Windows":
        return _set_start_with_system_windows(enabled)
    if _SYSTEM == "Linux":
        return _set_start_with_system_linux(enabled)
    if _SYSTEM == "Darwin":
        return _set_start_with_system_macos(enabled)
    return False


def get_start_with_system() -> bool:
    """Returns True if the app is currently registered for system startup."""
    if _SYSTEM == "Windows":
        return _get_start_with_system_windows()
    if _SYSTEM == "Linux":
        return _get_start_with_system_linux()
    if _SYSTEM == "Darwin":
        return _get_start_with_system_macos()
    return False


# ---------------------------------------------------------------------------
# Main sync logic
# ---------------------------------------------------------------------------

def prepare_update(profile_path: str | None = None) -> dict | None:
    """Downloads Betterfox + overrides and computes the final user.js content
    and diff against the current file — without writing anything to disk.

    Returns a dict describing the prepared update, or None if preparation
    failed (profile not found, download failed, etc. — the reason is
    printed to stdout as usual). Pass the returned dict to apply_update()
    to actually commit it. Splitting these two steps is what makes a
    preview/dry-run screen possible: the GUI can show exactly what would
    change before anything is written, without re-downloading or
    re-computing when the user confirms.
    """
    base_dir = get_base_path()

    if is_firefox_running():
        print("[warn] Firefox is currently running.")
        print("       Changes will apply, but won't take effect until Firefox restarts.\n")
    elif not PSUTIL_AVAILABLE:
        print("[warn] psutil not installed — cannot check if Firefox is running.")
        print("       Run: pip install psutil\n")

    if not profile_path:
        profile_path = get_firefox_profile_path()
    if not profile_path:
        print("Could not locate default Firefox profile.")
        return None
    if not os.path.isdir(profile_path):
        print(f"Profile folder not found: {profile_path}")
        print("If it's on a removable drive, reconnect it and try again.")
        return None
    print(f"Target profile: {profile_path}\n")

    if is_profile_in_use(profile_path) and not is_firefox_running():
        print("[warn] This profile appears to be in use by a running browser.")
        print("       Changes will apply, but won't take effect until it restarts.\n")

    print("Downloading latest Betterfox user.js...")
    try:
        response = requests.get(BETTERFOX_URL, timeout=15)
    except requests.exceptions.Timeout:
        print("Download timed out. Check your internet connection and try again.")
        return None
    except requests.exceptions.ConnectionError:
        print("Connection failed. Check your internet connection and try again.")
        return None

    if response.status_code != 200:
        print(f"Download failed (HTTP {response.status_code}).")
        return None

    user_js_content = response.text

    # Version comparison
    latest_version    = get_latest_version()
    installed_version = get_installed_version(base_dir)

    if latest_version and installed_version:
        if latest_version == installed_version:
            print(f"Version: up to date (v{latest_version})")
        else:
            print(f"Version: v{installed_version} → v{latest_version}")
    elif latest_version:
        print(f"Version: installing v{latest_version} for the first time")
    print()

    # Append overrides: common → OS-specific → hardware-specific
    system = platform.system()
    os_override_map = {
        "Windows": "windows-overrides.js",
        "Darwin":  "mac-overrides.js",
        "Linux":   "linux-overrides.js",
    }
    os_filename = os_override_map.get(system)

    if not os_filename:
        print(f"  [warn]  Unrecognized OS '{system}', no OS-specific overrides available.")

    print("Detecting hardware...")
    hw_filename = get_hardware_override_filename()
    if hw_filename:
        print(f"  [hw]     {hw_filename}")
    else:
        print("  [warn]  Could not identify hardware, skipping hardware overrides.")
    print()

    print("Loading overrides:")
    for filename in filter(None, ["common-overrides.js", os_filename, hw_filename]):
        content = fetch_override(filename, base_dir)
        if content:
            user_js_content += "\n\n" + content
    print()

    # Read existing user.js for migration diff before overwriting
    target_file = os.path.join(profile_path, "user.js")
    old_user_js_content = ""
    if os.path.exists(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            old_user_js_content = f.read()

    diff = (
        diff_prefs(old_user_js_content, user_js_content)
        if old_user_js_content
        else {"added": {}, "removed": {}, "changed": {}}
    )

    return {
        "profile_path":      profile_path,
        "base_dir":          base_dir,
        "target_file":       target_file,
        "old_content":       old_user_js_content,
        "new_content":       user_js_content,
        "diff":              diff,
        "latest_version":    latest_version,
        "installed_version": installed_version,
        "os_filename":       os_filename,
        "hw_filename":       hw_filename,
    }


def apply_update(prepared: dict) -> None:
    """Commits a previously prepared update (see prepare_update()) to disk.

    Runs stale-pref migration, creates a backup, atomically writes the new
    user.js, and records the synced version. Operates entirely on data
    already computed by prepare_update() — no re-downloading.
    """
    profile_path        = prepared["profile_path"]
    base_dir            = prepared["base_dir"]
    target_file         = prepared["target_file"]
    old_user_js_content = prepared["old_content"]
    user_js_content     = prepared["new_content"]
    diff                = prepared["diff"]
    latest_version      = prepared["latest_version"]

    # Show diff summary
    if old_user_js_content:
        print_diff_summary(diff)
        print()

    # Clean up prefs removed in this update
    print("Running migration...")
    clean_stale_prefs(old_user_js_content, user_js_content, profile_path)
    print()

    # Backup then write
    create_backup(target_file)
    _atomic_write(target_file, user_js_content)

    if latest_version:
        save_installed_version(base_dir, latest_version)
        print(f"\nSuccessfully updated to v{latest_version}! Restart Firefox to apply changes.")
    else:
        print("\nSuccessfully updated user.js! Restart Firefox to apply changes.")


def main(profile_path: str | None = None):
    """Full sync in one call: prepare + apply back to back.

    Preserves the exact behaviour of the original single-pass main() for
    the CLI and any caller that doesn't need a preview step in between.
    """
    prepared = prepare_update(profile_path=profile_path)
    if prepared is None:
        return
    apply_update(prepared)


if __name__ == "__main__":
    main()
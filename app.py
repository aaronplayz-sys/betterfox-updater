import sys
import os
import ctypes
import queue
import threading
import time
import subprocess
import webbrowser

# Must run before `import pystray` below — pystray triggers gi's typelib
# loading internally on Linux, and gi needs GI_TYPELIB_PATH set before that
# happens. Only relevant in the frozen (PyInstaller) build: PyInstaller's
# --add-data bundles the AppIndicator/Gtk typelib files into a
# "gi_typelibs" folder inside the extracted app, but gi has no way to know
# to look there unless this env var points at it explicitly. Without this,
# gi silently fails to find AppIndicator3 even though the files are present
# in the bundle, and pystray falls back to its far less reliable Xorg
# backend — this was the root cause of a tray icon that didn't respond to
# clicks at all on some Linux desktop environments (see project issues).
if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
    _meipass = getattr(sys, "_MEIPASS", None)
    if _meipass:
        _typelib_dir = os.path.join(_meipass, "gi_typelibs")
        if os.path.isdir(_typelib_dir):
            os.environ["GI_TYPELIB_PATH"] = _typelib_dir

import tkinter.messagebox as tkmsg
import customtkinter as ctk
from PIL import Image, ImageTk
from typing import Optional
import pystray
from pystray import MenuItem as TrayItem
from update_betterfox import (
    is_firefox_running,
    PSUTIL_AVAILABLE,
    START_WITH_SYSTEM_SUPPORTED,
    get_start_with_system,
    set_start_with_system,
    install_linux_desktop_entry,
    get_base_path,
    get_all_profiles,
    add_custom_profile,
    remove_custom_profile,
    is_profile_in_use,
    get_latest_app_version,
    get_installed_version,
    get_latest_version,
    load_config,
    save_config,
    is_check_due,
    save_last_checked,
    list_backups,
    restore_backup,
    prepare_update as prepare_update_logic,
    apply_update as apply_update_logic,
    main as run_update_logic,
)

try:
    from plyer import notification as plyer_notify
    PLYER_AVAILABLE = True
except ImportError:
    PLYER_AVAILABLE = False


APP_VERSION   = "1.13.0"
RELEASES_URL  = "https://github.com/aaronplayz-sys/betterfox-updater/releases"

INTERVAL_LABELS = ["On launch only", "Daily", "Weekly", "Every 4 weeks"]
INTERVAL_KEYS   = ["on_launch", "daily", "weekly", "every_4_weeks"]
LABEL_TO_KEY    = dict(zip(INTERVAL_LABELS, INTERVAL_KEYS))
KEY_TO_LABEL    = dict(zip(INTERVAL_KEYS, INTERVAL_LABELS))

# Appearance. "System" relies on darkdetect, which can't see the dark theme on
# some Linux desktops (e.g. XFCE), so users can force Light or Dark.
THEME_LABELS = ["System", "Light", "Dark"]
THEME_KEYS   = ["system", "light", "dark"]
THEME_LABEL_TO_KEY = dict(zip(THEME_LABELS, THEME_KEYS))
THEME_KEY_TO_LABEL = dict(zip(THEME_KEYS, THEME_LABELS))

# (light mode, dark mode) pairs so text stays readable in both themes
TEXT_COLOR  = ("gray10", "gray90")
STATUS_BLUE = ("#1F538D", "#6CB4EE")
WARN_YELLOW = ("#9A6700", "#FFD700")


# ---------------------------------------------------------------------------
# Thread-safe stdout bridge
# ---------------------------------------------------------------------------

class QueueStream:
    """Redirects print() output from worker threads into a queue."""
    def __init__(self, q: queue.Queue):
        self._queue = q

    def write(self, text: str):
        if text:
            self._queue.put(text)

    def flush(self):
        pass


log_queue: queue.Queue = queue.Queue()


# ---------------------------------------------------------------------------
# Queue poller
# ---------------------------------------------------------------------------

def _poll_queue():
    try:
        while True:
            text = log_queue.get_nowait()
            log_box.insert("end", text)
            log_box.see("end")
    except queue.Empty:
        pass
    app.after(100, _poll_queue)


# ---------------------------------------------------------------------------
# Profile picker helpers
# ---------------------------------------------------------------------------

profile_list: list[dict] = []
backup_paths: list[str]  = []


def _profile_label(p: dict) -> str:
    """Picker text for a profile: detected, default, custom or custom-but-missing."""
    if p.get("custom"):
        return f"{p['name']}  (custom, missing)" if p.get("missing") else f"{p['name']}  (custom)"
    return f"{p['name']}  (default)" if p["is_default"] else p["name"]


def _load_profiles(select_path: str | None = None):
    """Fills the picker. If select_path is given, that profile is selected
    afterwards (used right after adding a custom profile)."""
    profiles = get_all_profiles()
    profile_list.clear()
    profile_list.extend(profiles)

    if not profiles:
        profile_menu.configure(values=["No profiles found"], state="disabled")
        profile_menu.set("No profiles found")
        _refresh_remove_button()
        return

    labels = [_profile_label(p) for p in profiles]
    profile_menu.configure(values=labels, state="normal")

    index = 0
    if select_path:
        target = os.path.normcase(os.path.abspath(select_path))
        for i, p in enumerate(profiles):
            if os.path.normcase(os.path.abspath(p["path"])) == target:
                index = i
                break
    profile_menu.set(labels[index])
    _refresh_remove_button()


def _get_selected_profile() -> dict | None:
    label  = profile_menu.get()
    labels = [_profile_label(p) for p in profile_list]
    try:
        return profile_list[labels.index(label)]
    except ValueError:
        return None


def _on_profile_change(_choice: str):
    _refresh_remove_button()
    _refresh_backup_menu()
    _start_version_check()


def _refresh_remove_button():
    """The remove button only applies to manually added (custom) profiles."""
    profile = _get_selected_profile()
    is_custom = bool(profile and profile.get("custom"))
    remove_profile_button.configure(state="normal" if is_custom else "disabled")


def _add_profile_folder():
    """Lets the user pick any profile folder (Firefox Portable, a fork, etc.)."""
    from tkinter import filedialog
    path = filedialog.askdirectory(title="Choose a browser profile folder", mustexist=True)
    if not path:
        return
    ok, message = add_custom_profile(get_base_path(), path)
    if not ok:
        tkmsg.showerror("Can't Add Profile", message)
        return
    _load_profiles(select_path=path)
    _refresh_backup_menu()
    _start_version_check()


def _remove_profile():
    """Removes the selected custom profile from the list. Never deletes files."""
    profile = _get_selected_profile()
    if not profile or not profile.get("custom"):
        return
    if not tkmsg.askyesno(
        "Remove Profile",
        f"Remove \"{profile['name']}\" from the list?\n\n"
        "The profile folder and its files are not deleted.",
    ):
        return
    remove_custom_profile(get_base_path(), profile["path"])
    _load_profiles()
    _refresh_backup_menu()
    _start_version_check()


# ---------------------------------------------------------------------------
# Profile folder
# ---------------------------------------------------------------------------

def _open_profile_folder():
    """Opens the selected Firefox profile directory in the system file manager."""
    import platform as _platform
    profile = _get_selected_profile()
    if not profile:
        return
    path = profile["path"]
    if not os.path.exists(path):
        tkmsg.showerror("Folder Not Found", f"Profile folder does not exist:\n{path}")
        return
    try:
        system = _platform.system()
        if system == "Windows":
            os.startfile(path)
        elif system == "Darwin":
            subprocess.run(["open", path], check=True)
        else:
            subprocess.run(["xdg-open", path], check=True)
    except Exception as e:
        tkmsg.showerror("Error", f"Could not open folder:\n{e}")


# ---------------------------------------------------------------------------
# Version check
# ---------------------------------------------------------------------------

def _run_version_check():
    app.after(0, lambda: version_label.configure(
        text="Checking for updates...", text_color="gray"
    ))
    installed = get_installed_version(get_base_path())
    latest    = get_latest_version()

    def _update():
        if not installed and not latest:
            version_label.configure(text="Could not check version", text_color="gray")
        elif not installed:
            version_label.configure(
                text=f"Betterfox not yet installed  (latest: v{latest})",
                text_color="gray",
            )
        elif not latest:
            version_label.configure(
                text=f"Installed: v{installed}  (could not fetch latest)",
                text_color="gray",
            )
        elif installed == latest:
            version_label.configure(
                text=f"Up to date: v{installed} ✓",
                text_color="#50C878",
            )
        else:
            version_label.configure(
                text=f"v{installed} installed  →  v{latest} available",
                text_color="#FFA500",
            )

    app.after(0, _update)


def _start_version_check():
    threading.Thread(target=_run_version_check, daemon=True).start()


# ---------------------------------------------------------------------------
# Backup menu helpers
# ---------------------------------------------------------------------------

def _friendly_backup_name(path: str) -> str:
    name  = os.path.basename(path)
    stamp = name.split(".backup.")[-1]
    try:
        dt = __import__("datetime").datetime.strptime(stamp, "%Y%m%d-%H%M%S")
        return dt.strftime("%Y-%m-%d  %H:%M:%S")
    except ValueError:
        return stamp


def _refresh_backup_menu():
    profile = _get_selected_profile()
    backups = list_backups(profile["path"]) if profile else []

    backup_paths.clear()
    backup_paths.extend(backups)

    if backups:
        labels = [_friendly_backup_name(p) for p in backups]
        restore_menu.configure(values=labels, state="normal")
        restore_menu.set(labels[0])
        restore_button.configure(state="normal")
    else:
        restore_menu.configure(values=["No backups found"], state="disabled")
        restore_menu.set("No backups found")
        restore_button.configure(state="disabled")


# ---------------------------------------------------------------------------
# Shared UI helpers
# ---------------------------------------------------------------------------

def _set_buttons(state: str):
    update_button.configure(state=state)
    preview_button.configure(state=state)
    restore_button.configure(state=state)
    open_folder_button.configure(state=state)
    add_profile_button.configure(state=state)
    profile_menu.configure(state="disabled" if state == "disabled" else "normal")
    if state == "normal":
        _refresh_remove_button()
    else:
        remove_profile_button.configure(state="disabled")


def _check_firefox_on_startup():
    if PSUTIL_AVAILABLE and is_firefox_running():
        firefox_banner.configure(
            text="⚠  Firefox is running — migration will be skipped if you update now",
            text_color="#FFA500",
        )
    elif not PSUTIL_AVAILABLE:
        firefox_banner.configure(
            text="psutil not installed — install it to enable Firefox detection",
            text_color="orange",
        )


# ---------------------------------------------------------------------------
# Self-update check
# ---------------------------------------------------------------------------

def _run_app_update_check():
    latest = get_latest_app_version()
    if not latest:
        return
    if latest != APP_VERSION:
        app.after(0, lambda: _show_app_update_banner(latest))


def _show_app_update_banner(latest: str):
    app_update_button.configure(
        text=f"⬆  Updater v{latest} available — click to download",
        text_color="#FFA500",
    )
    app_update_button.pack(pady=(0, 4))


def _open_releases():
    webbrowser.open(RELEASES_URL)


# ---------------------------------------------------------------------------
# Tray icon
# ---------------------------------------------------------------------------

_tray_icon: Optional[pystray.Icon] = None
_quit_event = threading.Event()


def _find_icon_path(filename: str) -> str | None:
    """Finds an icon file in _MEIPASS (frozen) or assets/ (dev)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = os.path.join(meipass, filename)
        if os.path.exists(p):
            return p
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", filename)
    return p if os.path.exists(p) else None


def _load_tray_image() -> Image.Image:
    """Returns a PIL Image for the tray icon, falling back to a plain square."""
    for name in ("AppIcon1024.png", "favicon.ico"):
        path = _find_icon_path(name)
        if path:
            return Image.open(path).resize((64, 64), Image.LANCZOS)
    # Fallback: plain blue square
    return Image.new("RGB", (64, 64), color="#5865F2")


def _restore_from_tray():
    """Shows the main window and brings it to focus. Thread-safe."""
    app.after(0, lambda: (
        app.deiconify(),
        app.lift(),
        app.focus_force(),
    ))


def _tray_check_now():
    """Triggered from the tray menu — runs a background update check."""
    threading.Thread(target=_background_check, daemon=True).start()


def _quit_app():
    """Cleanly shuts down the schedule loop, tray icon, and main window."""
    _quit_event.set()
    if _tray_icon:
        _tray_icon.stop()
    app.after(0, app.destroy)


def _minimize_to_tray():
    """Hides the window when minimizing to tray.

    Uses withdraw() on Windows/macOS, where tray click-to-restore is
    reliable. Uses iconify() on Linux instead — this keeps a taskbar/
    window-list entry visible, so the window can still be restored via
    the taskbar or Alt+Tab even on desktop environments where the tray
    icon doesn't respond to clicks (see project issues — tray behaviour
    genuinely differs across GNOME/XFCE/KDE and isn't fully solved yet).
    withdraw() would hide the window with no fallback path back to it.
    """
    import platform as _platform
    if _platform.system() == "Linux":
        app.iconify()
    else:
        app.withdraw()


def _setup_tray():
    """Creates and starts the pystray icon in a background thread.

    Skipped on macOS — pystray's AppKit backend conflicts with tkinter's
    main thread ownership of the NSApplication run loop, causing EXC_BREAKPOINT.
    The close button exits normally on macOS as a result.
    """
    import platform as _platform
    system = _platform.system()

    if system == "Darwin":
        # Revert to normal close behaviour on macOS
        app.protocol("WM_DELETE_WINDOW", _quit_app)
        return

    # Diagnostic info — helps triage tray issues reported on Linux desktop
    # environments other than the ones already tested (GNOME/XFCE/KDE tray
    # behaviour genuinely differs; see project issues for examples).
    desktop_env = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    print(f"  [tray]  Platform: {system}, Desktop: {desktop_env}")
    print(f"  [tray]  pystray backend: {pystray.Icon.__module__}")
    if system == "Linux" and pystray.Icon.__module__.endswith("_xorg"):
        print(
            "  [tray]  Hint: using the Xorg fallback, so tray clicks may not work.\n"
            "          Running from source? Install python3-gi and\n"
            "          gir1.2-ayatanaappindicator3-0.1, then recreate the venv with\n"
            "          `python3 -m venv --system-site-packages .venv`."
        )

    global _tray_icon

    image = _load_tray_image()
    menu  = pystray.Menu(
        TrayItem("Betterfox Updater", None, enabled=False),
        pystray.Menu.SEPARATOR,
        TrayItem("Open", lambda icon, item: _restore_from_tray()),
        TrayItem("Check for Updates Now", lambda icon, item: _tray_check_now()),
        pystray.Menu.SEPARATOR,
        TrayItem("Quit", lambda icon, item: _quit_app()),
    )

    _tray_icon = pystray.Icon(
        "BetterfoxUpdater",
        image,
        "Betterfox Updater",
        menu,
    )

    # Left-click restores the window
    _tray_icon.default_action = lambda icon, item: _restore_from_tray()

    threading.Thread(target=_tray_icon.run, daemon=True).start()



# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

def _send_notification(title: str, message: str):
    """Sends a native OS notification via plyer.

    If plyer fails at runtime (e.g. its dynamic platform module resolution
    breaks inside a read-only AppImage mount), PLYER_AVAILABLE is flipped
    off so subsequent calls skip straight past without retrying and
    re-printing the same warning on every scheduled check.
    """
    global PLYER_AVAILABLE
    if not PLYER_AVAILABLE:
        return
    try:
        icon_path = _find_icon_path("favicon.ico") or _find_icon_path("AppIcon1024.png")
        plyer_notify.notify(
            title=title,
            message=message,
            app_name="Betterfox Updater",
            app_icon=icon_path or "",
            timeout=10,
        )
    except Exception as e:
        print(f"  [warn]  Notification failed, disabling for this session: {e}")
        PLYER_AVAILABLE = False


# ---------------------------------------------------------------------------
# Background schedule loop
# ---------------------------------------------------------------------------

def _background_check():
    """Checks for a Betterfox update and notifies if one is found."""
    base_dir  = get_base_path()
    installed = get_installed_version(base_dir)
    latest    = get_latest_version()
    save_last_checked(base_dir)
    app.after(0, _refresh_last_checked_label)

    if not latest:
        return

    # Refresh the version label on the main thread
    app.after(0, _start_version_check)

    if not installed:
        _send_notification(
            "Betterfox Updater",
            f"Betterfox v{latest} is available. Open the app to install it.",
        )
    elif latest != installed:
        _send_notification(
            "Betterfox Update Available",
            f"v{installed} → v{latest} is ready. Open Betterfox Updater to update.",
        )


def _schedule_loop():
    """Runs in a background thread, waking every 60 seconds to check if a
    scheduled update check is due."""
    while not _quit_event.wait(timeout=60):
        if is_check_due(get_base_path()):
            _background_check()


# ---------------------------------------------------------------------------
# Appearance (theme)
# ---------------------------------------------------------------------------

def _on_theme_change(choice: str):
    key = THEME_LABEL_TO_KEY.get(choice, "system")
    ctk.set_appearance_mode(key)
    cfg = load_config(get_base_path())
    cfg["appearance_mode"] = key
    save_config(get_base_path(), cfg)


# ---------------------------------------------------------------------------
# Interval selector
# ---------------------------------------------------------------------------

def _on_interval_change(choice: str):
    cfg = load_config(get_base_path())
    cfg["check_interval"] = LABEL_TO_KEY.get(choice, "weekly")
    save_config(get_base_path(), cfg)


def _load_interval_setting():
    """Reads check_interval from config. Updates the settings window's
    dropdown too, if that window is currently open."""
    cfg      = load_config(get_base_path())
    interval = cfg.get("check_interval", "weekly")
    label    = KEY_TO_LABEL.get(interval, "Weekly")
    if _settings_widgets["interval_menu"] is not None:
        _settings_widgets["interval_menu"].set(label)


# ---------------------------------------------------------------------------
# Start minimized toggle
# ---------------------------------------------------------------------------

def _on_start_minimized_toggle():
    cfg = load_config(get_base_path())
    cfg["start_minimized"] = bool(start_minimized_var.get())
    save_config(get_base_path(), cfg)


def _load_start_minimized_setting():
    cfg = load_config(get_base_path())
    start_minimized_var.set(1 if cfg.get("start_minimized", False) else 0)


# ---------------------------------------------------------------------------
# Start with system
# ---------------------------------------------------------------------------

def _on_start_with_system_toggle():
    enabled = bool(start_with_system_var.get())
    success = set_start_with_system(enabled)
    if not success:
        # Revert checkbox if registry write failed
        start_with_system_var.set(0)
        tkmsg.showerror(
            "Registry Error",
            "Could not update the startup registry entry. "
            "Try running the app as administrator."
        )
        return
    # Auto-enable start minimized when enabling start with system
    if enabled and not start_minimized_var.get():
        start_minimized_var.set(1)
        _on_start_minimized_toggle()


def _load_start_with_system_setting():
    """Reads the current OS registration state into the shared IntVar.
    Updates the settings window's checkbox state too, if open."""
    if START_WITH_SYSTEM_SUPPORTED:
        start_with_system_var.set(1 if get_start_with_system() else 0)
        if _settings_widgets["start_with_system_check"] is not None:
            _settings_widgets["start_with_system_check"].configure(state="normal")
    else:
        if _settings_widgets["start_with_system_check"] is not None:
            _settings_widgets["start_with_system_check"].configure(state="disabled")


# ---------------------------------------------------------------------------
# Update worker
# ---------------------------------------------------------------------------

def _run_update(profile_path: str):
    old_stdout = sys.stdout
    sys.stdout = QueueStream(log_queue)
    try:
        run_update_logic(profile_path=profile_path)
        app.after(0, _on_update_success)
    except Exception as e:
        log_queue.put(f"\n[ERROR]: {e}\n")
        app.after(0, _on_failure)
    finally:
        sys.stdout = old_stdout


def start_update():
    profile = _get_selected_profile()
    if not profile:
        tkmsg.showerror("No Profile", "No Firefox profile selected.")
        return

    if (PSUTIL_AVAILABLE and is_firefox_running()) or is_profile_in_use(profile["path"]):
        firefox_banner.configure(
            text="⚠  Firefox is running — migration will be skipped",
            text_color="#FFA500",
        )
        proceed = tkmsg.askyesno(
            title="Firefox is Running",
            message=(
                "Firefox is currently open.\n\n"
                "The migration step — which removes stale preferences left over "
                "from previous Betterfox versions — requires Firefox to be closed. "
                "If you continue now, that step will be skipped and your prefs.js "
                "will not be fully cleaned up.\n\n"
                "Close Firefox and update again for a complete update.\n\n"
                "Update anyway?"
            ),
        )
        if not proceed:
            return
    else:
        firefox_banner.configure(text="", text_color=WARN_YELLOW)

    log_box.delete("0.0", "end")
    status_label.configure(text="Status: Updating...", text_color=STATUS_BLUE)
    _set_buttons("disabled")
    threading.Thread(target=_run_update, args=(profile["path"],), daemon=True).start()


def _on_update_success():
    status_label.configure(text="SUCCESS: PLEASE RESTART FIREFOX", text_color="#50C878")
    log_queue.put("\n" + "=" * 30 + "\n")
    log_queue.put("Restart Firefox to apply changes.\n")
    log_queue.put("=" * 30 + "\n")
    _set_buttons("normal")
    _refresh_backup_menu()
    _start_version_check()


# ---------------------------------------------------------------------------
# Preview / dry-run
# ---------------------------------------------------------------------------

def _run_preview(profile_path: str):
    """Runs prepare_update() in a background thread and opens the preview
    window on the main thread once it's ready. Nothing is written to disk
    at this point — only computed."""
    old_stdout = sys.stdout
    sys.stdout = QueueStream(log_queue)
    try:
        prepared = prepare_update_logic(profile_path=profile_path)
        app.after(0, lambda: _on_preview_ready(prepared))
    except Exception as e:
        log_queue.put(f"\n[ERROR]: {e}\n")
        app.after(0, _on_failure)
    finally:
        sys.stdout = old_stdout


def start_preview():
    profile = _get_selected_profile()
    if not profile:
        tkmsg.showerror("No Profile", "No Firefox profile selected.")
        return

    log_box.delete("0.0", "end")
    status_label.configure(text="Status: Preparing preview...", text_color=STATUS_BLUE)
    _set_buttons("disabled")
    threading.Thread(target=_run_preview, args=(profile["path"],), daemon=True).start()


def _on_preview_ready(prepared: dict | None):
    status_label.configure(text="Status: Ready", text_color=TEXT_COLOR)
    _set_buttons("normal")
    if prepared is None:
        # prepare_update() already printed the reason to the log — e.g.
        # profile not found, download failed. Nothing more to do here.
        return
    show_preview_window(prepared)


def _run_apply_from_preview(prepared: dict):
    """Commits a previously-prepared update. Runs on a background thread,
    same pattern as _run_update(), but skips prepare_update() entirely
    since prepared already has everything computed."""
    old_stdout = sys.stdout
    sys.stdout = QueueStream(log_queue)
    try:
        apply_update_logic(prepared)
        app.after(0, _on_update_success)
    except Exception as e:
        log_queue.put(f"\n[ERROR]: {e}\n")
        app.after(0, _on_failure)
    finally:
        sys.stdout = old_stdout


def show_preview_window(prepared: dict):
    """Displays a summary of what a sync would change, without committing
    anything. Apply Changes commits exactly what was previewed — no
    re-download or re-computation happens between preview and apply."""
    win = ctk.CTkToplevel(app)
    win.title("Preview Changes")
    win.geometry("480x560")
    win.resizable(False, False)
    win.grab_set()

    app.update_idletasks()
    x = app.winfo_x() + (app.winfo_width()  - 480) // 2
    y = app.winfo_y() + (app.winfo_height() - 560) // 2
    win.geometry(f"+{x}+{y}")

    ctk.CTkLabel(win, text="Preview Changes", font=("Arial", 18, "bold")).pack(pady=(16, 4))

    # --- Version line ---
    installed = prepared["installed_version"]
    latest    = prepared["latest_version"]
    if installed and latest and installed != latest:
        version_text = f"v{installed}  →  v{latest}"
    elif latest:
        version_text = f"Installing v{latest}" if not installed else f"Up to date: v{latest}"
    else:
        version_text = "Version unknown"
    ctk.CTkLabel(win, text=version_text, font=("Arial", 13), text_color="gray").pack(pady=(0, 4))

    # --- Overrides applied ---
    override_names = ["common-overrides.js"]
    if prepared["os_filename"]:
        override_names.append(prepared["os_filename"])
    if prepared["hw_filename"]:
        override_names.append(prepared["hw_filename"])
    ctk.CTkLabel(
        win, text="Overrides: " + ", ".join(override_names),
        font=("Arial", 11), text_color="gray", wraplength=440,
    ).pack(pady=(0, 12))

    # --- Diff summary ---
    scroll = ctk.CTkScrollableFrame(win, width=440, height=340)
    scroll.pack(padx=20, pady=(0, 12), fill="both", expand=True)

    diff    = prepared["diff"]
    added   = diff["added"]
    changed = diff["changed"]
    removed = diff["removed"]

    if not prepared["old_content"]:
        ctk.CTkLabel(
            scroll, text="No existing user.js found — this will be a first-time install.",
            font=("Arial", 13), wraplength=400, justify="left",
        ).pack(anchor="w", pady=(4, 8))
    elif not any([added, changed, removed]):
        ctk.CTkLabel(
            scroll, text="No preference changes detected.",
            font=("Arial", 13), text_color="gray",
        ).pack(anchor="w", pady=(4, 8))
    else:
        def diff_section(title: str, items: dict, color: str, prefix: str):
            if not items:
                return
            ctk.CTkLabel(
                scroll, text=f"{title} ({len(items)})",
                font=("Arial", 13, "bold"), text_color=color, anchor="w",
            ).pack(fill="x", pady=(8, 2))
            for name in sorted(items.keys()):
                ctk.CTkLabel(
                    scroll, text=f"  {prefix} {name}",
                    font=("Arial", 12), anchor="w", justify="left",
                ).pack(fill="x")

        diff_section("Added",   added,   "#50C878", "+")
        diff_section("Changed", changed, "#FFA500", "~")
        diff_section("Removed", removed, "#E74C3C", "-")

    # --- Buttons ---
    def on_cancel():
        win.destroy()

    def on_apply():
        win.destroy()
        log_box.delete("0.0", "end")
        status_label.configure(text="Status: Updating...", text_color=STATUS_BLUE)
        _set_buttons("disabled")
        threading.Thread(target=_run_apply_from_preview, args=(prepared,), daemon=True).start()

    button_row = ctk.CTkFrame(win, fg_color="transparent")
    button_row.pack(pady=(0, 16))
    ctk.CTkButton(button_row, text="Cancel", width=140, fg_color="gray", command=on_cancel).pack(side="left", padx=(0, 8))
    ctk.CTkButton(button_row, text="Apply Changes", width=140, command=on_apply).pack(side="left")


# ---------------------------------------------------------------------------
# Restore worker
# ---------------------------------------------------------------------------

def _run_restore(backup_path: str, profile_path: str):
    old_stdout = sys.stdout
    sys.stdout = QueueStream(log_queue)
    try:
        success = restore_backup(backup_path, profile_path)
        app.after(0, _on_restore_success if success else _on_failure)
    except Exception as e:
        log_queue.put(f"\n[ERROR]: {e}\n")
        app.after(0, _on_failure)
    finally:
        sys.stdout = old_stdout


def start_restore():
    profile = _get_selected_profile()
    if not profile:
        tkmsg.showerror("No Profile", "No Firefox profile selected.")
        return

    selected_label = restore_menu.get()
    if not backup_paths or selected_label in ("No backups found", ""):
        return

    labels = [_friendly_backup_name(p) for p in backup_paths]
    try:
        backup_path = backup_paths[labels.index(selected_label)]
    except ValueError:
        return

    log_box.delete("0.0", "end")
    status_label.configure(text="Status: Restoring...", text_color=STATUS_BLUE)
    _set_buttons("disabled")
    threading.Thread(
        target=_run_restore, args=(backup_path, profile["path"]), daemon=True
    ).start()


def _on_restore_success():
    status_label.configure(text="RESTORED: PLEASE RESTART FIREFOX", text_color="#50C878")
    log_queue.put("\n" + "=" * 30 + "\n")
    log_queue.put("Backup restored. Restart Firefox\nto apply the previous settings.\n")
    log_queue.put("=" * 30 + "\n")
    _set_buttons("normal")


def _on_failure():
    status_label.configure(text="Operation Failed", text_color="red")
    _set_buttons("normal")


# ---------------------------------------------------------------------------
# Settings window
# ---------------------------------------------------------------------------

# Tracks the settings window's live widgets so functions that update
# settings (e.g. after a background check or a schedule run) can refresh
# them if the window happens to be open, without erroring if it isn't.
_settings_widgets = {
    "interval_menu": None,
    "start_with_system_check": None,
    "last_checked_label": None,
}


def _format_last_checked() -> str:
    """Returns a human-readable 'Last checked: ...' string from config,
    or a placeholder if no check has ever run."""
    cfg = load_config(get_base_path())
    raw = cfg.get("last_checked")
    if not raw:
        return "Last checked: never"
    try:
        dt = __import__("datetime").datetime.fromisoformat(raw)
        return f"Last checked: {dt.strftime('%Y-%m-%d  %H:%M')}"
    except ValueError:
        return "Last checked: unknown"


def _refresh_last_checked_label():
    """Updates the settings window's last-checked label if that window
    is currently open. Safe to call from any thread that also uses
    app.after(0, ...) to reach the main thread, same as other UI refreshes."""
    if _settings_widgets["last_checked_label"] is not None:
        _settings_widgets["last_checked_label"].configure(text=_format_last_checked())


def show_settings_window():
    """Displays the settings window with update interval, start minimized,
    and start with system controls. Non-modal — the main window stays usable."""
    win = ctk.CTkToplevel(app)
    win.title("Settings")
    win.geometry("420x430")
    win.resizable(False, False)

    # Keep it on top of the main window without blocking interaction with it
    win.transient(app)

    app.update_idletasks()
    x = app.winfo_x() + (app.winfo_width()  - 420) // 2
    y = app.winfo_y() + (app.winfo_height() - 430) // 2
    win.geometry(f"+{x}+{y}")

    ctk.CTkLabel(win, text="Settings", font=("Arial", 18, "bold")).pack(pady=(20, 16))

    # --- Update check interval ---
    ctk.CTkLabel(win, text="Check for updates:", font=("Arial", 13)).pack(pady=(4, 4))
    settings_interval_menu = ctk.CTkOptionMenu(
        win, values=INTERVAL_LABELS,
        command=_on_interval_change, width=220,
    )
    settings_interval_menu.pack(pady=(0, 16))
    _settings_widgets["interval_menu"] = settings_interval_menu

    cfg      = load_config(get_base_path())
    interval = cfg.get("check_interval", "weekly")
    settings_interval_menu.set(KEY_TO_LABEL.get(interval, "Weekly"))

    # --- Appearance ---
    ctk.CTkLabel(win, text="Appearance:", font=("Arial", 13)).pack(pady=(4, 4))
    settings_theme_menu = ctk.CTkOptionMenu(
        win, values=THEME_LABELS,
        command=_on_theme_change, width=220,
    )
    settings_theme_menu.pack(pady=(0, 16))
    settings_theme_menu.set(
        THEME_KEY_TO_LABEL.get(cfg.get("appearance_mode", "system"), "System")
    )

    # --- Start minimized ---
    settings_start_minimized_check = ctk.CTkCheckBox(
        win,
        text="Start minimized to tray",
        font=("Arial", 13),
        variable=start_minimized_var,
        command=_on_start_minimized_toggle,
    )
    settings_start_minimized_check.pack(pady=(4, 8))

    # --- Start with system ---
    settings_start_with_system_check = ctk.CTkCheckBox(
        win,
        text="Start with system",
        font=("Arial", 13),
        variable=start_with_system_var,
        command=_on_start_with_system_toggle,
        state="normal" if START_WITH_SYSTEM_SUPPORTED else "disabled",
    )
    settings_start_with_system_check.pack(pady=(0, 16))
    _settings_widgets["start_with_system_check"] = settings_start_with_system_check

    if not START_WITH_SYSTEM_SUPPORTED:
        ctk.CTkLabel(
            win, text="Not supported on this platform yet.",
            font=("Arial", 11), text_color="gray"
        ).pack(pady=(0, 8))

    settings_last_checked_label = ctk.CTkLabel(
        win, text=_format_last_checked(),
        font=("Arial", 11), text_color="gray"
    )
    settings_last_checked_label.pack(side="bottom", pady=(0, 2))
    _settings_widgets["last_checked_label"] = settings_last_checked_label

    ctk.CTkLabel(
        win, text=f"Betterfox Updater v{APP_VERSION}",
        font=("Arial", 11), text_color="gray"
    ).pack(side="bottom", pady=(0, 4))

    def _on_settings_close():
        _settings_widgets["interval_menu"] = None
        _settings_widgets["start_with_system_check"] = None
        _settings_widgets["last_checked_label"] = None
        win.destroy()

    def _on_quit_from_settings():
        if tkmsg.askyesno("Quit Betterfox Updater", "Quit the app completely?"):
            _quit_app()

    win.protocol("WM_DELETE_WINDOW", _on_settings_close)

    button_row = ctk.CTkFrame(win, fg_color="transparent")
    button_row.pack(side="bottom", pady=(8, 0))

    ctk.CTkButton(button_row, text="Close", width=120, command=_on_settings_close).pack(side="left", padx=(0, 8))
    # A GUI-reachable quit that doesn't rely on the tray menu — some Linux
    # desktop environments' tray icons don't respond to clicks at all,
    # which previously left users with no way to exit besides `kill`.
    ctk.CTkButton(
        button_row, text="Quit App", width=120,
        fg_color="#8B3A3A", hover_color="#A94442",
        command=_on_quit_from_settings,
    ).pack(side="left")




# ---------------------------------------------------------------------------
# Welcome screen
# ---------------------------------------------------------------------------

BETTERFOX_REPO_URL = "https://github.com/yokoffing/Betterfox"


def show_welcome_screen():
    """Displays a first-run welcome window. Blocks the main window until dismissed."""
    win = ctk.CTkToplevel(app)
    win.title("Welcome to Betterfox Updater")
    win.geometry("480x520")
    win.resizable(False, False)
    win.grab_set()

    app.update_idletasks()
    x = app.winfo_x() + (app.winfo_width()  - 480) // 2
    y = app.winfo_y() + (app.winfo_height() - 520) // 2
    win.geometry(f"+{x}+{y}")

    scroll = ctk.CTkScrollableFrame(win, width=440, height=410)
    scroll.pack(padx=20, pady=(20, 10), fill="both", expand=True)

    def section_header(text: str):
        ctk.CTkLabel(
            scroll, text=text, font=("Arial", 14, "bold"), anchor="w"
        ).pack(fill="x", pady=(12, 2))

    def body_text(text: str):
        ctk.CTkLabel(
            scroll, text=text, font=("Arial", 13),
            wraplength=400, justify="left", anchor="w"
        ).pack(fill="x", pady=(0, 4))

    def link_button(text: str, url: str):
        ctk.CTkButton(
            scroll, text=text, font=("Arial", 13),
            fg_color="transparent", hover_color="gray",
            text_color=TEXT_COLOR,
            border_width=0, anchor="w",
            command=lambda: webbrowser.open(url),
        ).pack(anchor="w", pady=(0, 4))

    ctk.CTkLabel(
        scroll, text="Welcome to Betterfox Updater",
        font=("Arial", 18, "bold")
    ).pack(pady=(4, 12))

    section_header("What is Betterfox?")
    body_text(
        "Betterfox is a user.js template that improves Firefox's default settings "
        "for better privacy, performance, and security. It's maintained by yokoffing "
        "and updated with each Firefox release."
    )
    link_button("→  View Betterfox on GitHub", BETTERFOX_REPO_URL)

    section_header("What does this updater do?")
    body_text(
        "It downloads the latest Betterfox user.js, merges it with your personal "
        "override files, cleans up preferences removed in newer versions, and creates "
        "a timestamped backup before every change so you can always roll back."
    )

    section_header("Override files")
    body_text(
        "You can customize Firefox's behaviour by editing the override files placed "
        "next to this app. Your hardware and OS are detected automatically — the right "
        "file is applied without any configuration."
    )
    body_text("  •  common-overrides.js — applied on all platforms")
    body_text("  •  windows / mac / linux-overrides.js — your OS")
    body_text("  •  nvidia / amd / intel / apple-silicon-overrides.js — your GPU")
    body_text(
        "Any missing override files are downloaded from the repo automatically "
        "on your first sync and saved next to this app — open them in any text "
        "editor to customise your settings."
    )

    section_header("Getting started")
    body_text(
        "Select your Firefox profile from the dropdown, then click Update Now. "
        "Using Firefox Portable or a fork such as Waterfox? Use Add Profile "
        "to choose its profile folder. "
        "Restart Firefox when prompted to apply the changes. "
        "Closing the window minimizes the app to the system tray so it can "
        "notify you when updates are available."
    )

    def on_get_started():
        cfg = load_config(get_base_path())
        cfg["first_run"] = False
        save_config(get_base_path(), cfg)
        win.destroy()

    ctk.CTkButton(
        win, text="Get Started", font=("Arial", 14),
        width=200, height=40, command=on_get_started,
    ).pack(pady=12)


# ---------------------------------------------------------------------------
# Window icon
# ---------------------------------------------------------------------------

def _set_window_icon():
    import platform as _platform

    try:
        if _platform.system() == "Windows":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "Betterfox.Updater"
                )
            except Exception:
                pass
            path = _find_icon_path("favicon.ico")
            if path:
                app.iconbitmap(path)
        else:
            path = _find_icon_path("AppIcon1024.png")
            if path:
                img   = Image.open(path).resize((64, 64), Image.LANCZOS)
                photo = ImageTk.PhotoImage(img)
                app.iconphoto(True, photo)
                app._icon_ref = photo
    except Exception:
        pass


# ---------------------------------------------------------------------------
# GUI layout
# ---------------------------------------------------------------------------

# Apply the saved theme before any widgets exist so nothing flashes in the
# wrong colors on launch.
_saved_theme = load_config(get_base_path()).get("appearance_mode", "system")
ctk.set_appearance_mode(_saved_theme if _saved_theme in THEME_KEYS else "system")

app = ctk.CTk()
_set_window_icon()

# Withdraw/iconify before the event loop if start_minimized is configured —
# prevents the window from flashing briefly on startup. Linux uses iconify()
# for the same reason as _minimize_to_tray() — keeps a taskbar entry as a
# fallback path back into the window if the tray icon doesn't respond.
_startup_cfg = load_config(get_base_path())
if _startup_cfg.get("start_minimized", False):
    import platform as _startup_platform_check
    if _startup_platform_check.system() == "Linux":
        app.iconify()
    else:
        app.withdraw()

app.geometry("500x640")
app.title("Betterfox Updater")

# Intercept close button — minimize to tray instead of quitting
app.protocol("WM_DELETE_WINDOW", _minimize_to_tray)

# Title row with settings gear button
title_frame = ctk.CTkFrame(app, fg_color="transparent")
title_frame.pack(fill="x", padx=20, pady=(14, 4))

ctk.CTkLabel(title_frame, text="Betterfox Updater", font=("Arial", 20)).pack(side="left")

settings_button = ctk.CTkButton(
    title_frame,
    text="⚙",
    width=36,
    font=("Arial", 16),
    fg_color="transparent",
    text_color=TEXT_COLOR,
    hover_color="gray",
    border_width=0,
    command=show_settings_window,
)
settings_button.pack(side="right")

# Self-update banner
app_update_button = ctk.CTkButton(
    app, text="", font=("Arial", 13),
    fg_color="transparent", hover_color="gray",
    border_width=0, command=_open_releases,
)

# Firefox running banner
firefox_banner = ctk.CTkLabel(app, text="", font=("Arial", 13))
firefox_banner.pack(pady=(0, 4))

# Version status
version_label = ctk.CTkLabel(app, text="", font=("Arial", 13))
version_label.pack(pady=(0, 4))

# Profile picker
profile_frame = ctk.CTkFrame(app, fg_color="transparent")
profile_frame.pack(pady=(4, 2))
ctk.CTkLabel(profile_frame, text="Profile:", font=("Arial", 13)).pack(side="left", padx=(0, 8))
profile_menu = ctk.CTkOptionMenu(
    profile_frame, values=["Loading..."],
    command=_on_profile_change, width=250,
)
profile_menu.pack(side="left")

# Profile actions — labeled text buttons (icon-only buttons were easy to misread,
# e.g. the folder icon looking like a way to choose a profile)
profile_actions = ctk.CTkFrame(app, fg_color="transparent")
profile_actions.pack(pady=(0, 2))

open_folder_button = ctk.CTkButton(
    profile_actions, text="Open Folder", width=120, font=("Arial", 12),
    fg_color="transparent", border_width=1, text_color=TEXT_COLOR,
    command=_open_profile_folder,
)
open_folder_button.pack(side="left", padx=(0, 6))

add_profile_button = ctk.CTkButton(
    profile_actions, text="Add Profile…", width=120, font=("Arial", 12),
    fg_color="transparent", border_width=1, text_color=TEXT_COLOR,
    command=_add_profile_folder,
)
add_profile_button.pack(side="left", padx=(0, 6))

remove_profile_button = ctk.CTkButton(
    profile_actions, text="Remove Profile", width=120, font=("Arial", 12),
    fg_color="transparent", border_width=1, text_color=TEXT_COLOR,
    state="disabled", command=_remove_profile,
)
remove_profile_button.pack(side="left")

# Status
status_label = ctk.CTkLabel(app, text="Status: Ready", text_color=TEXT_COLOR)
status_label.pack(pady=(8, 4))

# Update / Preview buttons
button_row_main = ctk.CTkFrame(app, fg_color="transparent")
button_row_main.pack(pady=4)
update_button = ctk.CTkButton(button_row_main, text="Update Now", command=start_update, width=140)
update_button.pack(side="left", padx=(0, 8))
preview_button = ctk.CTkButton(
    button_row_main, text="Preview Changes", command=start_preview, width=140,
    fg_color="transparent", border_width=1, text_color=TEXT_COLOR,
)
preview_button.pack(side="left")

# Restore section
ctk.CTkLabel(app, text="── Restore a backup ──", text_color=TEXT_COLOR, font=("Arial", 13)).pack(pady=(14, 4))

restore_frame = ctk.CTkFrame(app, fg_color="transparent")
restore_frame.pack(pady=4)
restore_menu = ctk.CTkOptionMenu(restore_frame, values=["No backups found"], width=260)
restore_menu.pack(side="left", padx=(0, 8))
restore_button = ctk.CTkButton(
    restore_frame, text="Restore", command=start_restore, width=100, state="disabled"
)
restore_button.pack(side="left")

# --- Settings state ---
# These IntVars are shared between the main app and whatever settings-window
# widgets currently exist (see _settings_widgets and show_settings_window()).
# Keeping the variables here means they persist across settings window
# open/close cycles even though the widgets themselves get recreated each time.
start_minimized_var   = ctk.IntVar(value=0)
start_with_system_var = ctk.IntVar(value=0)

# Log box
log_box = ctk.CTkTextbox(app, width=440, height=220)
log_box.pack(pady=16, padx=20, fill="both", expand=True)

# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

app.after(100, _poll_queue)
app.after(150, _check_firefox_on_startup)
app.after(200, _load_profiles)
app.after(300, _refresh_backup_menu)
app.after(400, _start_version_check)
app.after(450, _load_interval_setting)
app.after(460, _load_start_minimized_setting)
app.after(470, _load_start_with_system_setting)
app.after(500, lambda: threading.Thread(target=_run_app_update_check, daemon=True).start())
app.after(600, _setup_tray)
app.after(700, lambda: threading.Thread(target=_schedule_loop, daemon=True).start())

# Show welcome screen on first run
_cfg = load_config(get_base_path())
if _cfg.get("first_run", True):
    app.after(800, show_welcome_screen)

app.mainloop()
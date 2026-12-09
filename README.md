# Betterfox Updater
A cross-platform, Python-based utility designed to automate the installation of [Betterfox](https://github.com/yokoffing/Betterfox) while preserving custom user overrides.

This project was inspired by [Betterfox Issue #167](https://github.com/yokoffing/Betterfox/issues/167) and aims to solve the "stalled updater" problem by providing a modular, hardware-aware sync tool.

Images below is a preview of what the app looks like on Windows 11, looks are simular with MacOS and Linux.

<p align="center">
    <img src="images/BetterfoxUpdater.png" alt="Betterfox Updater"/>
    <img src="images/BetterfoxUpdaterSucess.png" alt="Betterfox Updater Success"/>
</p>

## ⚠️ Antivirus Notice

Some antivirus engines may flag this app as suspicious. This is a known false positive with unsigned Python executables. The binary is not malicious. All reported detections have been investigated and confirmed clean by several vendors.

Microsoft Defender (Windows): The PyInstaller bootloader is rebuilt from source during CI to avoid the common Wacatac.B!ml heuristic signature. If you still see a warning, submit a false positive report at [microsoft.com/en-us/wdsi/filesubmission](https://www.microsoft.com/en-us/wdsi/filesubmission).

Microsoft Defender (macOS): Unsigned macOS binaries are more likely to trigger heuristic scanners. Submit a false positive report at the same link above if flagged.

Bitdefender ATC4: the Start with System feature writes to the Windows registry (HKCU\Run) to register the app at login, which behavioral engines can flag as a persistence mechanism. This has been confirmed clean by Bitdefender. If flagged, add the executable to Bitdefender's exceptions under Settings → Antivirus → Exceptions, or submit a false positive report at [bitdefender.com/consumer/support/answer/29358.](https://www.bitdefender.com/consumer/support/answer/29358/)

If you are concerned about any detection, you can verify the build yourself by running from source via the developer setup below, or inspect the full source code and CI workflow in this repo.

## 🦊 Supported Browsers

**Auto-detected:** standard Firefox installs, including Snap and Flatpak on Linux. The app finds your profiles through Firefox's own `profiles.ini`.

**Add manually:** Firefox Portable and Firefox-based forks such as Waterfox. Click **Add Profile…** under the profile picker and choose the profile folder (the one containing `prefs.js`). For Firefox Portable that is usually `Data\profile`. Added profiles appear as "(custom)" in the picker and work with Update, Preview, Backup and Restore like any other. **Remove Profile** only removes it from the list; your files are never deleted.

Tested with Firefox Portable on Windows and Linux, and Waterfox Portable on Windows. MacOS has not been tested, but the feature is there on all platforms, open an issue in the repository if there are issues.

> **Note:** Betterfox is written for a standard Firefox install via OS package. Forks can ship their own privacy and performance defaults, so some Betterfox settings may be redundant or behave differently there. Back up first (the app does this automatically after running once) and use **Preview Changes** to see exactly what will change.

Automatic detection for forks (LibreWolf, Zen Browser, etc.) isn't built yet, see the [To-do](#to-do) list. If you'd like to help test or contribute detection for a specific fork, please open an issue or PR.

## ✨ Key Features

- **Intelligent Profile Detection**: Automatically locates your Firefox profiles across Windows, MacOS, and Linux, and lets you add Firefox Portable or fork profiles by hand.

- **Modular Overrides**: Merges the latest Betterfox user.js with your personal tweaks (`common-overrides.js`, `windows-overrides.js`, `mac-overrides.js`, or `linux-overrides.js`). Missing override files are automatically downloaded from the repo as a fallback.

- **Hardware Aware**: Automatically detects your GPU or CPU and applies the right override file. Covers NVIDIA, AMD, and Intel GPUs on Windows and Linux; Apple Silicon vs Intel on MacOS.

- **Firefox Running Detection**: Warns you if Firefox is open before syncing, so you know to restart it after the update applies.

- **Backup & Restore**: Automatically creates a timestamped backup before every sync and keeps the last 5. A built-in restore menu lets you roll back to any previous configuration without touching the file system.

- **Modern GUI**: Includes a simple interface with a live progress log.

- **Scheduled Checks**: Automatically check upstream user.js changes with a specified interval.

- **Start on system boot**: Have the app run automatically in the background when you start your system.

## To-do
- [x] Add an app icon
- [x] Hardware detection to match override files to detected GPU/CPU
- [x] Notify user that user.js has been updated and suggest to update
- [x] Notify user that the app has been updated and suggest to update.
- [x] Tray icon / minimize to tray (MacOS needs a different solution)
- [x] Scheduled auto-checks
- [x] Start with System
- [x] First-run welcome screen
- [x] Open profile folder button
- [x] Diff view in the log
- [x] Replace Linux binary with an AppImage (added along with binary, not replaced)
- [ ] MacOS tray (proper native implementation) [Borked, may revisit in the future]
- [ ] Localization, would need help
- [x] Portable Firefox and manual profile folders (works with forks such as Waterfox)
- [ ] Automatic detection for Firefox forks (LibreWolf, Waterfox, Zen Browser, etc.)
- [x] Proper settings window, dedicated settings tab or dialog to give room to grow without cluttering the primary sync/update screen
- [x] Rollback safety net, dry-run showing exactly what would change before committing
- [x] Update check on the log itself, a small "X days since last check" or "last synced: <date>" in the main window
- [x] Dark/light theme toggle
- [ ] Export/import settings, the ability to backup config.json and override files as a zip

## How to Use

1. Download the latest release for your system from the [Releases](../../releases) page.
   > **Linux users:** the `.AppImage` is recommended. It bundles all dependencies and requires no system packages beyond FUSE (present on most distros). The raw `BetterfoxUpdater-Linux` binary is also available if you prefer to manage dependencies yourself. Make the AppImage executable before running: `chmod +x BetterfoxUpdater-x86_64.AppImage`
   >
   > **Known limitation:** Native update notifications do not work under the AppImage due to how its read-only mount interacts with plyer's platform detection. Scheduled checks still run correctly. The raw `BetterfoxUpdater-Linux` binary does not have this limitation.

2. Place any override files you want to customize in the same folder as the updater. If a file isn't found locally, it will be downloaded automatically.

   | File | Applied when |
   |---|---|
   | `common-overrides.js` | Always |
   | `windows-overrides.js` / `mac-overrides.js` / `linux-overrides.js` | Matches your OS |
   | `nvidia-overrides.js` / `amd-overrides.js` / `intel-gpu-overrides.js` | Matches your GPU (Windows / Linux) |
   | `apple-silicon-overrides.js` / `apple-intel-overrides.js` | Matches your Mac chip (macOS) |
3. Run the application and click **Update Now**, or **Preview Changes** to see exactly what would change first.
4. Restart Firefox to apply changes.

To roll back a sync, select a backup from the **Restore a backup** dropdown and click **Restore**, then restart Firefox.

## 🛠 Developer Setup

If you want to run the script manually or contribute to the project:

Note: This is written for systems running Ubuntu or Debian, it is possible to run on other distros.

**1. Clone & set up environment**
```
git clone https://github.com/aaronplayz-sys/betterfox-updater.git
cd betterfox-updater
python -m venv .venv
```

> **Linux:** the system tray needs PyGObject, which comes from your package manager rather than pip. Install the system packages first, then create the venv with access to them:
> ```
> sudo apt install python3-tk python3-gi gir1.2-ayatanaappindicator3-0.1
> python3 -m venv --system-site-packages .venv
> ```
> Without this, the tray icon appears but doesn't respond to clicks. Check the `[tray] pystray backend:` line in the console: it should say `_appindicator`, not `_xorg`.

**2. Activate virtual environment**

Windows: `.venv\Scripts\activate`

macOS / Linux: `source .venv/bin/activate`

**3. Install dependencies**
```
pip install -r requirements.txt
```

> `psutil` is optional but recommended — it enables Firefox running detection. The app works without it.

**4. Run the application**

CLI: `python update_betterfox.py`

GUI: `python app.py`

## 🔨 Building the Executable

Releases are built automatically via GitHub Actions when a version tag is pushed. To build manually:

```
pip install pyinstaller
```
```
pyinstaller --noconsole --onefile --collect-all customtkinter --hidden-import psutil --hidden-import pystray --hidden-import plyer --icon assets/favicon.ico --add-data "assets/favicon.ico;." --name BetterfoxUpdater app.py
```

> **Linux only**: tkinter and tray dependencies must be installed separately before building.
> ```
> sudo apt install python3-tk python3-gi gir1.2-ayatanaappindicator3-0.1
> ```

## 🚀 Releasing a New Version

Push a version tag and GitHub Actions will build all three platform executables and attach them to a GitHub Release automatically:

```
git tag v1.0.0
git push --tags
```

The workflow builds on `windows-latest`, `macos-latest`, and `ubuntu-latest` in parallel. The release will appear under the [Releases](../../releases) tab once all three jobs complete.

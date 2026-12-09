# Changelog

All notable changes to Betterfox Updater are documented here. Dates and specifics for versions prior to v1.4.0 are approximate, as formal changelogs began partway through development.

## [1.13.1]

### Fixed
- Firefox profiles weren't found on Linux with Firefox 147 and newer. Firefox now stores profiles under `~/.config/mozilla/firefox` (XDG Base Directory spec) instead of `~/.mozilla/firefox`. The app checks the new location first, respects `XDG_CONFIG_HOME`, and still falls back to the old, Snap and Flatpak locations.

### Testing
- Added tests for the Linux Firefox directory lookup order.

### Note
- This was discovered while testing 1.13.0

## [1.13.0]

### Added
- **Add Profile…** button: choose any profile folder manually, for Firefox Portable or Firefox-based forks such as Waterfox. Custom profiles show as "(custom)" in the picker and work with Update, Preview Changes, Backup and Restore.
- **Remove Profile** button: removes a custom profile from the list. The folder and its files are never deleted.
- Profile-in-use detection: the app checks the lock file inside the profile, so it also notices running forks and portable builds, which the old "firefox" process-name check missed.
- Profile folder validation with clear messages (no `prefs.js`, picked the profiles root instead of a profile, duplicate profile).
- Tests for custom profiles and lock detection.

### Changed
- Profile actions (Open Folder, Add Profile…, Remove Profile) are now labeled text buttons under the picker. The icon-only buttons were easy to misread.
- Updates now stop with a clear message if a profile folder is missing, for example an unplugged USB drive. Missing custom profiles are labeled "(custom, missing)".
- Stale-pref migration is skipped if the profile is in use by any running browser, not just one named "firefox".

### Fixed
- Preview Changes, the ⚙ gear, and the welcome screen links were nearly invisible in light mode.

### Documentation
- README: Supported Browsers section rewritten for portable and manual profile support; to-do list updated.

## [1.12.0]

### Added
- **Appearance setting** in Settings: choose System, Light, or Dark. The choice is saved to `config.json` (`appearance_mode`) and applied at launch, so the window never flashes the wrong theme.
- **Tray diagnostic hint** (Linux): when the tray falls back to the Xorg backend, the log explains why tray clicks may not work and how to fix it when running from source.

### Fixed
- Text was unreadable in light mode. Several labels used hard-coded white text, which disappeared on light backgrounds. This showed up on desktops such as XFCE, where the system dark theme isn't detected and the app defaulted to light. Status and warning text now adapts to the active theme.

### Documentation
- README: Developer Setup now covers creating the venv with `--system-site-packages` on Linux so the tray works when running from source.
- README: To-do list and How to Use updated for Preview Changes and the theme toggle.

## v1.11.0
### Added
- Preview Changes (dry-run) — shows exactly what a sync would add, change, and remove before writing anything, with Cancel/Apply.
### Changed
- Refactored `main()` into `prepare_update()` + `apply_update()` to support the preview screen; existing update behavior is unchanged.
### Testing
- Added a pytest suite covering preference parsing and diff logic.
- All writes to user.js, prefs.js, and config.json are now atomic.

## v1.10.0
### Fixed
- Root-caused and fixed the unresponsive Linux tray icon reported on XFCE (v1.9.0 shipped a safety net for this; this release fixes the actual cause). The Linux build now properly compiles and bundles PyGObject/AppIndicator bindings, so pystray correctly selects its `_appindicator` backend instead of silently falling back to the unreliable `_xorg` backend.
- Fixed native notifications failing on Linux with `ModuleNotFoundError: No module named 'plyer.platforms'` — plyer's platform backend is now explicitly collected during the build, since it's loaded dynamically at runtime in a way PyInstaller can't detect automatically.
- Installed `python-dbus` for plyer's Linux notification backend, removing a runtime fallback warning.

## v1.9.0
### Added
- Settings window consolidating update interval, start minimized, and start with system controls.
- "Last checked" timestamp displayed in Settings, refreshed after every check.
- Quit App button in Settings — an in-GUI way to exit that doesn't depend on the system tray.
### Fixed
- Minimizing to tray on Linux now uses `iconify()` instead of `withdraw()`, keeping a taskbar entry as a fallback if the tray icon is unresponsive on some desktop environments (reported on XFCE).
- Added `[tray]` diagnostic logging (desktop environment, pystray backend) to help triage future tray-related bug reports.

## v1.8.2
### Fixed
- AppImage builds now write `config.json` and override files to the writable directory containing the `.AppImage` itself, instead of failing inside the read-only mount.
- Notifications under the AppImage build now fail gracefully instead of crashing when plyer's platform detection breaks inside the read-only mount. Scheduled checks continue to work; only the native popup is affected.

## v1.8.1
### Added
- Linux builds are now also packaged as a self-contained `.AppImage`, alongside the existing raw binary.

## v1.8.0
### Added
- Open profile folder button next to the profile dropdown.
- Pref diff view in the sync log — shows a summary of added/changed/removed prefs after every update instead of a generic success message.

## v1.7.0
### Added
- System tray support on Windows and Linux — closing the window minimizes to tray instead of quitting.
- Scheduled background update checks with a configurable interval (On launch only / Daily / Weekly / Every 4 weeks).
- Native OS notifications when a new Betterfox version is found.
- Start with System — registers the app to launch at login (Windows registry, Linux XDG autostart, macOS LaunchAgent).
- Start minimized to tray option.
- Linux taskbar icon via a `.desktop` entry and WM_CLASS matching.

## v1.6.0
### Added
- First-run welcome screen explaining what Betterfox and the updater do.
- Downloaded override files are now saved locally instead of being used once and discarded.
### Changed
- Consolidated the separate version-cache file into `config.json`, with inline `_comments` documenting each field.

## v1.5.0
### Added
- Version tracking — compares your installed Betterfox version against the latest release and shows the status in the main window.
- Self-update check — notifies you when a newer version of the updater itself is available.

## v1.4.0
### Added
- App icon across all three platforms, including proper Windows taskbar integration.
- Multi-profile support — select which Firefox profile to update from a dropdown instead of only targeting `default-release`.
### Fixed
- GitHub Actions workflow updated for the Node.js 24 runner deprecation.

## v1.0.0 – v1.3.0
Initial development. Core sync logic, modular override files (common / OS / hardware-specific), Firefox profile auto-detection across Windows/macOS/Linux (including Snap and Flatpak Firefox on Linux), timestamped backup and restore, stale pref migration on update, and the first GitHub Actions release workflow.

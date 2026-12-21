# LimpiaPro

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

LimpiaPro is a free, open-source cleaner for Windows, inspired by CCleaner — with a native-feeling dark UI built on **PySide6 / Qt** (Windows 11 Mica backdrop, system accent color, Fluent fonts). It frees up disk space by removing temporary files and caches, and adds tools to manage startup programs, find duplicate files, update drivers through Windows Update and uninstall apps cleanly.

> [!WARNING]
> LimpiaPro deletes **real files** from your system: temp files, caches, and anything matching the bundled `winapp2.ini` rules. It automatically requests administrator privileges on launch. Always review what will be deleted before confirming, and use it at your own risk.

## How to use it (no coding needed)

You don't need any technical knowledge. The app automatically displays in **Spanish or English, following your Windows display language** (and you can change it in Settings), and every action is just buttons, lists and confirmations — **nothing is ever deleted until you review and confirm it**.

### 1. Start the app

- If you downloaded `LimpiaProSetup.exe` from the [Releases](../../releases) page: run it (per-user install, no admin prompt for the installer itself). The installer adds LimpiaPro to *Apps & features* and offers a desktop shortcut.
- Or download `LimpiaProPortable.zip` / `LimpiaPro.exe` and double-click it — nothing to install.
- If you have the source code: double-click `LimpiaPro.bat`.
- Windows will show a permission prompt (User Account Control). Click **Yes** — cleaning system files requires administrator rights.

### 2. Clean your PC — "Limpieza" tab

1. Wait a few seconds while the app analyzes your PC; the sizes update as it goes. If a recent scan is on disk, the app shows those numbers instantly and skips the scan.
2. Each row is a category (temp files, browser caches, recycle bin, app caches, winapp2 rules) with a checkbox. Uncheck anything you don't want to touch.
3. Click **Vista previa** / *Preview* to see the exact list of files that would be deleted (first 1,000 entries).
4. Click **Limpiar seleccionado** / *Clean selected*, review the summary and confirm. As soon as the cleanup finishes the app **analyzes again by itself**, so the numbers you see are the real ones left on disk.
5. By default the Recycle Bin entry empties the bin. In *Ajustes* → behaviour you can switch to **move to the Recycle Bin instead of deleting** (recoverable cleanup).

### 3. Startup — "Arranque" tab

Three sub-tabs:

- **Apps de inicio** — programs that launch with Windows. Select one and click *Desactivar seleccionada* / *Disable selected* to stop it. You can undo this later from *Reactivar desactivadas...* / *Re-enable disabled...*.
- **Tareas programadas** — Windows scheduled tasks, with activate/deactivate buttons.
- **Procesos activos** — running processes. Select one and *Terminar proceso* / *End process* closes it. Be careful: force-closing a program can lose unsaved work.

### 4. Find duplicate files — "Duplicados" tab

1. Click the folder box to choose where to search (for example, your Documents folder).
2. Click **Buscar duplicados** / *Find duplicates* and wait for the scan.
3. Results come in groups: an "original" file and its duplicates. Check the copies you want to remove and click *Eliminar seleccionados* / *Delete selected*. Keep at least one copy per group. Files modified after the scan are skipped.

### 5. Windows Update cleanup — "Windows Update" tab

Removes old update leftovers that Windows keeps "just in case". Click **Analizar** / *Analyze* to measure, then **Limpiar** / *Clean* to clean. It can take several minutes and requires administrator.

### 6. Drivers — "Controladores" tab

Uses Windows Update as the only source (no third-party driver databases, firmware/BIOS is never offered):

1. Click **Buscar actualizaciones** / *Check for updates* to list the driver updates Windows Update offers.
2. Tick the ones you want (nothing is pre-selected; GPU/network/chipset/storage drivers are marked as critical) and click **Instalar seleccionados** / *Install selected*.
3. Before installing anything the app checks it can proceed (admin, AC power, free disk, no pending reboot, online) and creates the safety net: a **System Restore point** and a **backup of the current drivers**. If the restore point cannot be created, nothing is installed. Drivers are installed one at a time and the app never reboots on its own.
4. **Revertir seleccionado** / *Roll back* returns a device to its previous driver (the same operation as Device Manager's "Roll Back Driver"). Drivers installed with LimpiaPro are remembered between sessions so they can still be reverted later.

### 7. Uninstall apps — "Desinstalar" tab

- Lists the programs installed on your PC. Select one and click *Desinstalar* / *Uninstall* to run its normal uninstaller.
- After uninstalling, *Buscar restos* / *Find leftovers* finds leftover files and registry entries the uninstaller missed, and can delete them.

### 8. See what the app did — "Registro" tab

A log of everything LimpiaPro has done in this session.

### 9. Settings — "Ajustes" tab

- **Appearance**: Dark / Light / System theme (applied instantly).
- **Language**: Automatic, Spanish or English (applied instantly, no restart).
- **Behaviour**: analyze automatically on start, confirm before cleaning, move to the Recycle Bin instead of deleting.
- **Locations**: open the data folder, the logs and the cache.

### Frequently asked questions

- **Is it safe?** LimpiaPro always shows a preview and asks for confirmation before deleting anything. Every deletion goes through a central safety layer: system folders, drive roots, your known folders (Documents, Desktop, Downloads, Pictures, ...), the Recent shell tree and anything reached through a junction/symlink can never be deleted as a folder. It only removes temp files, caches and similar junk — never your documents or photos. The one to watch: the *Papelera* category really empties the Recycle Bin.
- **Why does it ask for administrator?** System locations (Windows temp, update cache, ...) are protected; without admin rights those categories cannot be cleaned.
- **Where are the logs?** `%LOCALAPPDATA%\LimpiaPro\logs\limpiapro_error.log` (errors and startup timings) and `audit.jsonl` (every operation). Settings and the scan cache live in `%LOCALAPPDATA%\LimpiaPro\`.
- **Something looks wrong. Where do I report it?** Open an issue on GitHub and attach `limpiapro_error.log` — it records the error and is useful for diagnosis.

---

## For developers

### Features

- **System cleanup** — scans and cleans Windows temp files, browser caches, recycle bin, app data and more, driven by the bundled community-maintained [winapp2.ini](https://github.com/MoscaDotTo/Winapp2) database (thousands of rules, with `Detect`/`ExcludeKey`/`RECURSE`/`REMOVESELF` support).
- **Duplicate finder** — multithreaded duplicate file scanner using BLAKE2b hashing.
- **Startup manager** — view, enable and disable `Run`/`RunOnce` registry entries and startup-folder items with transactional rollback.
- **Scheduled tasks & processes** — list and toggle scheduled tasks; inspect and kill running processes (critical processes are protected).
- **Windows Update cleanup** — DISM component-store cleanup to reclaim disk space.
- **Driver updater** — detects driver updates via Windows Update (COM/WUAPI), installs them with a restore point + driver export safety net, and rolls back with `DiRollbackDriver`.
- **Advanced uninstaller** — lists installed apps, launches their uninstallers safely (argument lists, no shell), and searches for leftover files and registry keys afterwards.
- **Safety layer** — one gate (`limpiapro/safety.py`) for every destructive operation: protected roots, critical OS files, and a strict no-delete-through-reparse-points policy.
- **Activity log** — a built-in log page, plus `limpiapro_error.log` in `%LOCALAPPDATA%\LimpiaPro\logs\` for diagnostics.
- **Installers** — Inno Setup per-user installer, one-file exe and OneDir portable zip.

### Requirements

- Windows 10 or 11
- Python 3.10+ (CI runs 3.10–3.14)

### Getting started

#### From a release (no Python needed)

Download the asset you prefer from the [Releases](../../releases) page: `LimpiaProSetup.exe` (installer), `LimpiaProPortable.zip` (instant start), or `LimpiaPro.zip` / `LimpiaPro.exe`. Run it and accept the UAC prompt — the app needs administrator privileges to clean system locations. `SHA256SUMS.txt` lists the checksums of every asset.

#### From source

```bash
git clone https://github.com/luisMiguelMendozaGuevara/LimpiaPro.git
cd LimpiaPro
pip install -r requirements.txt
python limpiador.py
```

On Windows you can also just double-click `LimpiaPro.bat`.

### Building the executable

```bash
pip install -r requirements-dev.txt
python -m PyInstaller --noconfirm LimpiaPro.spec       # dist/LimpiaPro.exe (one-file)
python -m PyInstaller --noconfirm LimpiaProPortable.spec  # dist/LimpiaProPortable/ (OneDir)
python -m PyInstaller --noconfirm LimpiaProDebug.spec   # console variant for debugging
```

The installer is built with Inno Setup 6 (`ISCC.exe`), and the whole release (build, sign if a certificate is configured, zip, checksums, upload) runs with `upload_release.py`. See `docs/CODE_SIGNING.md` for signing.

### Running tests

```bash
python -m pytest tests/ -v
```

The Qt tests run headless (`QT_QPA_PLATFORM=offscreen`) and every per-user path is redirected with `LIMPIAPRO_DATA_DIR`, so the suite never touches real user data.

### Project structure

| Path | Role |
| --- | --- |
| `limpiador.py` | Entry point (`limpiapro.app_qt.main()`) |
| `limpiapro/` | Core package: controller, categories, winapp2 parser, safety gate, duplicates, startup, tasks, processes, uninstaller, audit log, utils |
| `limpiapro/drivers/` | Driver updater: WUAPI backend, preflight/restore point, rollback, persistent install history |
| `limpiapro/services/` | Versioned scan cache (`CacheService`) |
| `limpiapro/i18n/` | Spanish/English string tables |
| `limpiapro/ui/` | PySide6 GUI: main window, pages (clean, duplicates, startup, uninstall, update, drivers, log, settings), theme, icons, workers |
| `winapp2.ini` | Community cleaning-rules database |
| `installer/` | Inno Setup script (`LimpiaPro.iss`) |
| `tests/` | pytest suite |
| `LimpiaPro*.spec` | PyInstaller build specs |
| `docs/` | Release notes, signing, audit-log guide, archived plans |

### Known limitations

- **Driver install/rollback is not exercised in CI** — it talks to Windows Update COM (`wuapi.dll`) and `newdev.dll`; the suite covers conversion, ordering, safety preflight, download-result handling and history with fakes, not real hardware.
- **No end-to-end GUI automation** — the Qt tests build windows offscreen and drive the controller; there is no robot clicking the real UI.
- **Signing needs a certificate** — releases are unsigned unless `LIMPIAPRO_SIGN_PFX` / `LIMPIAPRO_SIGN_THUMBPRINT` is configured (see `docs/CODE_SIGNING.md`).

## Support / Donate

LimpiaPro is developed and maintained in my free time, for free. If it has been useful to you and you'd like to support its development, you can make a donation. Any amount helps and is greatly appreciated:

👉 [Donate via PayPal](https://paypal.me/BLACWARG)

Thank you for your support!

---

## Credits

- **[Winapp2](https://github.com/MoscaDotTo/Winapp2)** — the bundled `winapp2.ini` cleaning-rules database, licensed [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) by its contributors. It is redistributed unmodified, with its original attribution header intact.
- Built with [Qt](https://www.qt.io/) via [PySide6](https://doc.qt.io/qtforpython-6/).

## License

The code of this project is licensed under the [MIT License](LICENSE).

`winapp2.ini` is a third-party work distributed under its own CC BY-SA 4.0 license; that file is not covered by the MIT license.

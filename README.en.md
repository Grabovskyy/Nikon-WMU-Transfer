# Nikon WMU Transfer

[Polish version (Polski)](README.md)

Windows desktop app for downloading photos (JPG, NEF) and videos (MOV) from **Nikon cameras
over Wi-Fi** that use the **PTP/IP** protocol — the same stack as the official
**Wireless Mobile Utility (WMU)** app. The PTP/IP implementation is custom (no libgphoto2).
The app is **read-only**: it never deletes or changes anything on the memory card.

Tested on **Nikon D5300**. Other WMU-listed models should work the same way
(see [Camera compatibility](#camera-compatibility)).

## Features

- Automatic camera connection and reconnect after dropouts, with a clear status indicator.
- Lazy-loaded thumbnail grid (visible items first), with on-disk cache.
  The file list appears progressively while loading.
- Filters: JPG / NEF / MOV, date range, “Not downloaded only”. Sort by capture date.
- Multi-select, “Download selected”, “Download all new”.
- Downloads via `GetPartialObject` in 1 MB chunks to a `.part` file, resume from the last
  byte, rename when complete. Existing files are never overwritten
  (same name gets a ` (1)`, ` (2)`, … suffix).
- Downloaded file modification time is set to the capture date.
- Download history in SQLite, downloaded files marked with a green badge on thumbnails.
- Queue with pause and cancel (including per-file), per-file and overall progress,
  speed, and ETA.
- Destination folder picker, optional `YYYY-MM-DD` subfolders.
- Live mode: every few seconds detects new shots (and reacts to ObjectAdded)
  and downloads them automatically.
- Dark / light / system theme, HiDPI, keyboard shortcuts, remembered settings
  and window layout.
- Onboarding screen with step-by-step instructions, clear error messages — including
  192.168.1.1 conflicts with a home router.
- Rotating log file, debug mode (PTP/IP packet headers in hex), “Copy log” button.

## Camera compatibility

The app connects over **PTP/IP** like **Wireless Mobile Utility**:
enable Wi-Fi on the camera, join the PC to the hotspot (`Nikon_…`), then download.
**SnapBridge-only** models (no WMU) are **not supported**.

### Tested

- Nikon **D5300** (built-in Wi-Fi)

### Expected to work (same Wi-Fi / WMU stack)

**DSLRs with built-in Wi-Fi:** D5500, D7200, D750

**DSLRs + WU-1a adapter:** D3200, D3300, D5200, D7100, Df

**DSLRs + WU-1b adapter:** D600, D610

### Possible (WMU, other product lines — untested)

- **Nikon 1:** J3, J4, J5, S1, S2, V2, V3, AW1
- Selected **COOLPIX** models from the WMU list (e.g. A, P330 / P520 / P530 / P600 / P610 / P7800 / P900,
  S / AW / L series on Nikon’s official WMU list)

UI filters target JPG / NEF / MOV (and NRW). Other extensions may show as “OTHER”
but can still be downloaded.

### Not supported

SnapBridge-only cameras, including D3400, D3500, D5600, D7500, D500, D780, D850,
the **Z** series, and newer models without WMU.

Lists follow Nikon’s WMU vs SnapBridge documentation. The PTP/IP handshake was
tuned for the D5300 — other models may differ slightly.
If your model works or doesn’t, please open an issue.

## Requirements

- Windows 10 or 11
- Python 3.12 (to run from source and build)
- PySide6 (installed automatically from `requirements.txt`)

## Running

Easiest: double-click **`run.bat`**. On first run it creates a `.venv` virtualenv
and installs dependencies.

Manually:

```bat
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Building the .exe

Run **`build.bat`**. It installs PyInstaller and builds a single
`dist\NikonWMUTransfer.exe` you can run without installing Python.

## Connecting the camera

1. On the camera: **MENU → Setup Menu → Wi-Fi → Network connection → Enable**
   (or insert / enable a **WU-1a** / **WU-1b** adapter if required).
   The camera creates a Wi-Fi network named like `Nikon_WU2_…` / `Nikon_…`.
2. On Windows, join that network (password, if set, is under **MENU → Wi-Fi → Network settings**).
   “No internet” is normal.
3. If the PC is also plugged into a router at 192.168.1.1, unplug Ethernet
   or disable that adapter — many cameras from this era also use **192.168.1.1**.
4. Lengthen auto power-off and use a charged battery. Don’t connect a phone to
   Wireless Mobile Utility at the same time.
5. Click **Connect** (Ctrl+K) or wait — with auto-connect enabled, the app will
   find the camera on its own.

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+K | Connect / disconnect |
| F5 | Refresh file list |
| Ctrl+D | Download selected |
| Ctrl+Shift+D | Download all new |
| Ctrl+P | Pause / resume download |
| Ctrl+Shift+X | Cancel download |
| Ctrl+L | Live mode |
| Ctrl+A / Esc | Select all / clear selection |
| Ctrl+O | Open destination folder |
| Ctrl++ / Ctrl+- / Ctrl+wheel | Thumbnail size |
| Ctrl+, | Settings |
| Ctrl+H | Download history |
| Ctrl+T | Toggle theme |
| F12 | Diagnostics and log |
| F1 | Shortcut list |

## Troubleshooting

- **“Connection refused”** at 192.168.1.1 — almost always means a router answered,
  not the camera. Disconnect Ethernet / the other Wi-Fi adapter and join the camera network.
- **“Camera not responding”** — check that the PC is on the `Nikon_…` network
  and the camera hasn’t gone to sleep.
- **“Camera rejected the connection”** — the camera is linked to another device or
  didn’t finish the previous session. Toggle Wi-Fi off and on on the camera.
- The **Diagnostics** window (F12) shows PC network addresses, route to the camera,
  subnet-conflict warnings, and the log. **Copy log** puts everything on the clipboard.
- Debug mode (Settings or Diagnostics) writes PTP/IP packet headers and the start of
  each packet to the log in hex.

## Where the app stores data

Folder `%LOCALAPPDATA%\NikonWMUTransfer`:

- `settings.json` — settings (including a one-time random computer GUID),
- `history.sqlite3` — download history,
- `thumbs\` — thumbnail cache,
- `logs\nikon_downloader.log` — rotating log (5 × 2 MB).

## Code layout

| Module | Role |
|---|---|
| `nikon_downloader/ptpip.py` | PTP/IP transport: channel init, transactions, data phases, Probe, events, PTP ops |
| `nikon_downloader/ptp_data.py` | Parsing DeviceInfo, ObjectInfo, PTP strings/arrays, events |
| `nikon_downloader/connection.py` | Worker thread (sole socket owner), priority queue, keepalive, reconnect, live mode |
| `nikon_downloader/downloader.py` | `.part` files, resume, unique names, finalize |
| `nikon_downloader/database.py` | SQLite download history |
| `nikon_downloader/settings.py` | JSON settings |
| `nikon_downloader/netdiag.py` | Network diagnostics and error messages |
| `nikon_downloader/logging_setup.py` | Rotating log and debug mode |
| `nikon_downloader/gui/` | PySide6 UI: main window, thumbnail model/delegate, download panel, dialogs, themes |

### Worker thread priorities

The worker runs in small steps (one PTP transaction per step) so GUI commands
(pause, cancel) can be handled between steps. Order:

1. file downloads,
2. on-screen thumbnails,
3. file list loading,
4. remaining thumbnails,
5. keepalive (`GetStorageIDs` after 10 s idle).

The GUI talks to the worker only via Qt signals, so the UI never freezes.

## License and provenance

The PTP/IP implementation was written from scratch from the public protocol specs
(PTP — ISO 15740, PTP/IP — CIPA DC-005). The project contains no airnef or libgphoto2 code.
It is not affiliated with Nikon Corporation.

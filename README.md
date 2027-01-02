# Light Slide

A cross-platform **Python + PySide6** desktop lighting controller inspired by **QLC+** that analyzes video files in real time and translates them into expressive live **DMX512** lighting.

Instead of rigid 1:1 pixel mapping, Light Slide summarizes frames into soft feathered sampling zones, dominant color palettes, and luminance/motion energy envelopes — then glides fixtures smoothly using asymmetric exponential smoothing, gamma curves, Kelvin color-temperature balance, and RGBW/RGBA white & amber channel extraction.

---

## Features

- **Pluggable DMX Output Backends**
  - **Mock / Dry-Run** — test offline with live swatches and 512-channel universe heatmap
  - **uDMX / Lixada USB-DMX (`libusb`)** — native `16C0:05DC` control transfers via `pyusb` + bundled `libusb-package` (same protocol as QLC+ uDMX)
  - **ENTTEC Open DMX USB** (FTDI raw serial @ 250,000 baud `8N2`, host-timed `BREAK`/`MAB`)
  - **ENTTEC DMX USB Pro** (buffered framing: `0x7E 0x06 lenL lenH 0x00 ..512.. 0xE7`)
  - **Art-Net UDP** (`OpCode 0x5000`, port `6454`, unicast or broadcast)
  - **sACN / ANSI E1.31 UDP** (standard multicast `239.255.0.U:5568` or unicast)
  - **QLC+ WebSocket Bridge** (`ws://localhost:9999/qlcplusWS` delta `CH|<ch>|<val>` streaming)
- **QLC+ Compatibility**
  - Import basic `.qxw` workspace fixture patches (automatically converts 0-indexed QLC+ Universe/Address to 1-indexed DMX addresses).
- **Expressive Video-to-Lighting Engine**
  - Play/pause, scrub, loop, playback speed (`0.25x`–`2.0x`), FPS readout, and mute/audio sync.
  - **Region / Zone Sampling:** Presets + draggable/resizable boxes with cosine-feathered soft masks.
  - **Dominant Color Extraction:** Fast k-means top 1–8 dominant palette sorted by coverage × vibrance.
  - **Motion / Energy to Intensity:** Blend frame luminance and inter-frame motion delta into dimmer pulses.
  - **Lighting Feel:** Asymmetric Attack/Release EMA smoothing, Gamma curve, Saturation boost, CCT Kelvin balance, White (`W`) & Amber (`A`) extraction, and instant **BLACKOUT** (`Ctrl+B`).
- **Dark Lighting-Console UI**
  - Tabs: *Video & Analyzer*, *Fixtures / Patch*, *Output / USB-DMX*, and *Simple Desk* (paged 16-fader manual override bank).
  - Save/Load JSON project presets.

---

## Project Layout

```text
lumen_dmx/
├── main.py                         # Application entry point
├── requirements.txt
├── scripts/
│   └── generate_test_video.py      # Synthetic moving-gradient/energy test video generator
├── lumen_dmx/
│   ├── models.py                   # Data models, fixture profiles, zone presets, JSON presets
│   ├── qxw_importer.py             # QLC+ (.qxw) XML fixture patch reader
│   ├── video_analyzer.py           # OpenCV decoding, soft-zone, dominant color & motion analysis
│   ├── dmx_mapper.py               # EMA smoothing math, gamma/sat/CCT, RGBW/A, DMX packing
│   ├── engine.py                   # Real-time threaded video -> analyzer -> mapper -> DMX loop
│   ├── dmx_output/
│   │   ├── base.py                 # DMXBackend interface & serial port discovery
│   │   ├── mock.py                 # Mock / Dry-Run backend
│   │   ├── usb_dmx.py              # Open DMX USB & DMX USB Pro serial framing
│   │   ├── artnet.py               # Art-Net UDP sender
│   │   ├── sacn.py                 # sACN / E1.31 UDP sender
│   │   └── qlc_ws.py               # QLC+ WebSocket bridge client
│   └── ui/
│       ├── theme.py                # Dark lighting-console QSS stylesheet
│       ├── widgets.py              # Draggable zone canvas, palette bar, swatches, DMX heatmap
│       ├── video_tab.py            # Video & Analyzer tab
│       ├── fixtures_tab.py         # Fixtures / Patch tab (+ .qxw import)
│       ├── output_tab.py           # Output / USB-DMX tab
│       ├── simple_desk_tab.py      # Simple Desk manual override faders
│       └── main_window.py          # Top console bar, tabs, presets, audio sync, shortcuts
└── tests/
    └── test_core.py                # Unit & integration tests
```

---

## Standalone Mac App (No Terminal Required)

A PyInstaller spec ([`LumenDMX.spec`](LumenDMX.spec)) and GitHub Actions workflow ([`.github/workflows/build-macos.yml`](.github/workflows/build-macos.yml)) are included to build a self-contained **`Light Slide.app`** inside a drag-to-Applications **`.dmg`**:

1. Push this folder to GitHub (GitHub Actions automatically builds `LightSlide-AppleSilicon-arm64.dmg` on a macOS runner).
2. Open the **Actions** tab → click the finished workflow → download the `.dmg` artifact.
3. Open the `.dmg`, drag **Light Slide** into **Applications**, then **Right-Click → Open** the first time (macOS Gatekeeper confirmation for unsigned/ad-hoc apps).

After that, just double-click **Light Slide** from Applications or Launchpad — no Terminal, Python, or `pip` needed. Presets and generated demo videos are saved safely in `~/Documents/Light Slide/`.

---

## Setup & Run (From Source)

```bash
cd lumen_dmx
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1. Generate a synthetic test video (optional — also available via the UI 'Demo Video' button)
python scripts/generate_test_video.py --output test_visuals.mp4 --duration 12 --fps 30

# 2. Launch the desktop console
python main.py --video test_visuals.mp4
```

Run the test suite:

```bash
pytest -v
```

### Keyboard Shortcuts
- `Space` — Play / Pause video
- `Ctrl+B` — Toggle global **BLACKOUT**

---

## QLC+ Bridge Mode

1. Start QLC+ with its built-in web interface enabled:
   ```bash
   qlcplus --web
   ```
2. In Light Slide, open **Output / USB-DMX**, select **QLC+ WebSocket Bridge**, confirm `ws://localhost:9999/qlcplusWS`, and click **Apply & Connect**.
3. Optionally, open **Fixtures / Patch → Import QLC+ .qxw...** to pull your existing fixture addresses straight from your QLC+ workspace.

---

## OS-Specific USB / FTDI Driver Notes

> **Important:** Only one application can hold a USB serial DMX port at a time. Close QLC+ or serial monitors before connecting directly in Light Slide.

### Linux
1. Add your user to the `dialout` group (or `uucp` on Arch) so you can open `/dev/ttyUSB*` without `sudo`:
   ```bash
   sudo usermod -aG dialout $USER
   # Log out and back in for the change to take effect.
   ```
2. Optional udev rule for ENTTEC / FTDI adapters (`/etc/udev/rules.d/99-ftdi-dmx.rules`):
   ```udev
   SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", MODE="0666", GROUP="dialout"
   ```
   Reload with `sudo udevadm control --reload-rules && sudo udevadm trigger`.
3. If ModemManager probes new serial ports and stalls Open DMX briefly, blacklist FTDI `0403:6001` or stop ModemManager.

### Windows
A ready-made `LightSlide-Windows-x86_64.exe` is attached to the GitHub release; no Python is needed. It is not code-signed, so if SmartScreen warns you, choose **More info → Run anyway**.

For a **uDMX / Lixada** adapter (16C0:05DC), Windows also needs the WinUSB driver: run [Zadig](https://zadig.akeo.ie/), pick the uDMX device and install **WinUSB**.

For **FTDI** adapters (Open DMX, DMX USB Pro):
1. Install the official **FTDI VCP (Virtual COM Port)** driver from FTDI's website (not the Zadig WinUSB driver — `pyserial` needs a `COMx` virtual serial port).
2. In **Device Manager → Ports (COM & LPT)**, note the assigned port (e.g., `COM3`).
3. For **Open DMX USB**, open *Port Settings → Advanced* and set **Latency Timer** to `1 ms` for smoother fades.

### macOS
1. Modern macOS (Big Sur+) includes built-in FTDI VCP drivers (`/dev/cu.usbserial-*`).
2. Prefer `/dev/cu.usbserial-*` over `/dev/tty.usbserial-*` for non-blocking open.
3. If you see jitter with Open DMX USB, lower the refresh rate slider to `25–30 Hz` or use a buffered **DMX USB Pro** adapter.

---

## How the Math & Framing Work

- **Asymmetric EMA smoothing (`lumen_dmx/dmx_mapper.py`):**
  Uses frame-rate-independent coefficient $\alpha = 1 - e^{-\Delta t / \tau}$ with separate rise (`attack_ms`) and fall (`smoothing_ms`) time constants, so beats punch crisply and fades glide organically.
- **DMX512 framing (`lumen_dmx/dmx_output/usb_dmx.py`):**
  - *Open DMX:* 250k baud `8N2`, ~120 µs `BREAK`, ~20 µs `MAB`, start code `0x00`, 512 channel bytes.
  - *DMX USB Pro:* `[0x7E, 0x06, 0x01, 0x02, 0x00, <512 bytes>, 0xE7]` (518 bytes total).
- **Threading (`lumen_dmx/engine.py`):**
  A dedicated daemon thread ticks at `refresh_hz` (default `35 Hz`), decoding video frames only when due via `time.monotonic()`, while running `DMXMapper` and backend transmission every tick so smoothing glides, Simple Desk overrides, and blackout remain responsive even when paused.

<h1 align="center">Orchard Frame</h1>

<p align="center">An offline photo frame for iPads running Orchard Linux · v0.0.1</p>

Photos fill the screen. Tap to reveal controls or swipe to move between pictures. Send a photo over local Wi-Fi, then disconnect the laptop and phone. The slideshow runs on the iPad.

**Prototype by Tom Ballard.** [Simulated checks](validation/RESULTS.md) have passed. Physical iPad validation is pending. [Credits](CREDITS.md) · [MIT](LICENSE)

## Prepare on the XPS

The source checkout contains the app and synthetic sample album. The XPS downloads the pinned ARM64 dependencies once and checks their hashes before packaging them for the iPad. Use Git, Python 3 with pip, Bash and GNU tar.

```sh
git clone https://github.com/tcballard/omarchy-orchard-frame.git
cd omarchy-orchard-frame
./scripts/prepare-ipad
```

Copy `dist/Orchard-Frame-v0.0.1-ARM64.tar.gz` to a fresh user directory on the tablet using your usual transfer method. For a development checkout on Linux, use `./build --online` instead of the offline installer.

## Start on the iPad

Use a terminal in the existing graphical session as the normal user. The offline kit expects ARM64 Linux, glibc 2.28 or newer, standard CPython 3.13 or 3.14 with venv and pip, and the existing Wayland or X11 session. OpenSSL is needed for temporary pairing certificates. The launchers never install services, edit a compositor, change partitions or touch boot files.

```sh
tar -xzf Orchard-Frame-v0.0.1-ARM64.tar.gz
cd orchard-frame
uname -m
python3 -V
./build
./orchard-frame
```

`./build` verifies the bundled wheel hashes and installs into the local .venv without a network. Use a fresh extraction. To choose your own folder, quit the demo, then run the following. An empty directory also works for an uploads-only frame.

```sh
mkdir -p "$HOME/Pictures/Frame"
./orchard-frame "$HOME/Pictures/Frame"
```

A directory is selected at launch. Its top-level files are read in filename order. Restart to rescan files copied in from outside. Phone uploads appear automatically and follow the local album. All albums share the same inbox unless you pass a separate private `--state DIR`. To test without touching your real inbox, use `--state "$HOME/.local/share/orchard-frame-demo"`.

## The first minute

- Tap the photo. From left to right the toolbar has favourite, crop, previous, pause or play, next, add photos, and settings. It hides after five seconds. Swipe horizontally to move even when paused. The heart remembers your selection locally.
- Pictures start in Fit with a charcoal matte. Crop fills the panel. Drag along the excess width or height, then tap Done. Fit photo restores the complete image. No editing touches the original.
- In settings, enable the clock if wanted. Set a change interval from 10 seconds to an hour. The transition is a 0.9-second fade. Enable Dim at night and choose start, end and brightness. Local time comes from the iPad. An accurate system clock and timezone matter offline.
- Preview quiet hours shades the image for 12 seconds. Tap to end it early. The preview always uses software shading. Back out to the photo for the live schedule.
- To leave, open settings and tap Exit frame. A keyboard can use the arrow keys, Space, H, C, S, A and Escape.

## Send from a phone

1. Put the phone and tablet on the same trusted home LAN. Tap the landscape icon with a plus. A two-minute invitation starts. No listener exists before this action. If autodetection picks another interface, relaunch with `--bind` followed by the tablet's private Wi-Fi IPv4 address. Only the selected IP and port (default 8443) are used. Client isolation or a firewall can prevent access.
2. Scan the QR code with the phone. The default certificate is temporary and self-signed, so the browser may warn. Verify its full SHA-256 fingerprint against the tablet before continuing. If the phone cannot verify it, cancel and use a trusted certificate with an IP subject alternative name for this address. Supply `--cert /path/to/chain.pem --key /path/to/key.pem` at launch. Do not install unknown root certificates or disable browser checks. The six-digit code matches the request to the phone and cannot authenticate an unverified server on its own.
3. Check that the same six digits are visible on both screens, then tap Allow on the tablet. Choose a picture on the phone and tap Send to frame. The fresh photo takes over once decoded. Each subsequent send uses the same tab. Reloading loses the in-memory credential.
4. **Disconnect phone** is under the same add button. A small amber dot on that button indicates an open session. Disconnecting, exiting or ten minutes of elapsed session time revokes access. Decline or close cancels an unapproved request. Switch off Wi-Fi and swipe back and forward. Restart the application offline to check persistence.

The QR secret is in the URL fragment. A one-time exchange issues a temporary upload token. The HTTPS server serves one local page, exposes no list or image retrieval endpoint and admits one sender. All scripts run locally. Keep the QR private and avoid forwarding the LAN port. This is a prototype for trusted home networks. It has not had an independent security audit.

## Resource limits and recovery

- The frame retains the current photo and preloads one successor. Preloading waits for a fade to finish. The display is repainted on change, including once per minute for the clock. The 2048 × 1536 panel uses 12 MiB per 32-bit full-size surface. Total process use also includes the UI, SDL framebuffer, conversion buffers and short-lived decoders.
- JPEG, PNG and single-image HEIC/HEIF. At most 24 MiB per file, 16,000 pixels on either axis, 52 MP JPEG or 16 MP PNG/HEIF. Larger phone captures may need a smaller JPEG export. Some HEIF variants, bursts, HDR and animated images may be rejected or lose colour fidelity. The browser can send a supported file even when its own preview is unavailable.
- JPEG requests decoder subsampling where possible. Each decode has a 448 MiB address-space ceiling, 18-second soft CPU limit and a 30-second wall timeout. These are ceilings, not typical usage or a sandbox. Malformed or expensive pictures are skipped until restart. The last usable picture stays visible. If all fail, Add photos remains available.
- Up to 5,000 local files and 1,000 imports. A 512 MiB inbox includes both originals and display copies. Pending writes need temporary headroom. Low space or a full inbox refuses imports without evicting photos. The app does not manage free space by deleting originals.
- State defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/orchard-frame`. Imported originals live under `inbox/<sha256>/original.<ext>` with their metadata, potentially including GPS. Only the local display JPEG is normalised and stripped of metadata. Duplicate imports compare original bytes. Imports stage in a private temporary directory and publish by rename. Incomplete staging directories are cleaned on restart. Settings use atomic replacement. A clean exit records the current photo without a write on every slide.
- The default schedule darkens pixels. This does not turn down an LCD backlight or guarantee energy savings. If Orchard exposes a known, writable brightness control, opt in with `--backlight /sys/class/backlight/NAME/brightness` after checking the exact node. Never run the app as root. The app reads the prior value, dims relative to it and restores it when controls open, quiet hours end, or the app exits normally or via SIGTERM, SIGHUP or SIGINT. Forced termination and power loss cannot run cleanup. SDL requests temporary screensaver inhibition and releases it on exit. Check compositor support on the device.

## XPS demo and tests

From a source checkout on an x86-64 XPS, use the explicit one-time online build to get native packages. The tablet's ARM wheels are not used on the XPS.

```sh
./build --online
./orchard-frame --window 1024x768
./tests/run
.venv/bin/python tests/soak.py 180 2 2048x1536
```

For an extended headless test use `tests/soak.py 28800 60 2048x1536` with the same Python interpreter. Soak arguments are seconds, interval in seconds and dimensions. The idle sample adds 15 seconds. The default test backend is SDL dummy. Test a real display separately with the regular launcher.

The optional two-client demo runs on a development computer. It creates its own throwaway certificate, pins the public key in the isolated test browser, scans the live QR from the SDL surface, exercises touch and restarts offline. It saves real framebuffers and a browser screenshot. The browser is only a test dependency. Run it on a disposable development profile.

```sh
.venv/bin/python -m pip install playwright==1.62.0 zxing-cpp==3.2.2
.venv/bin/python -m playwright install chromium
.venv/bin/python tests/demo.py captures
```

Alternatively set `CHROMIUM` to a working Chromium executable. For another ARM64 Python ABI with compatible wheels, stage the matching dependencies using pip download on the XPS and install into a fresh tablet venv using pip with an explicit local wheel directory. Do not replace the system Python.

## Uninstall

Exit the frame first. From this unpacked directory run `./uninstall` to remove its private virtual environment. The project is portable. Move the unpacked directory to the wastebasket when finished. The selected album and private state directory are left alone. Back up any uploads before separately archiving that state. There is no daemon, account or boot entry to remove.

## Source and notices

The device archive includes the application, example album and ARM64 wheels. Development tests and validation records remain in the source checkout.

DM Sans is bundled under the SIL Open Font License. Open Sans Light uses Apache 2.0. See assets for notices and licences. The original upstream Python wheels carry their distribution metadata and licence files. The example photos depict fictional subjects.

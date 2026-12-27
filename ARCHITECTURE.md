# Orchard Frame

The iPad runs one standalone SDL application. It has no dependency on an Omarchy plugin host, a laptop or a network during playback.

- `frame.py` owns the event loop, slideshow and touch gestures. `ui.py` draws controls when needed.
- `photos.py` reads local originals, handles atomic writes and controls the optional backlight. A short-lived process decodes each photo within resource limits. The slideshow keeps the current photo and prepares a single successor.
- `receiver.py` opens an opt-in HTTPS listener and serves `phone.html`. A temporary, approved sender can upload a photo. No endpoint returns stored images. The main loop picks up a new display copy after the import commits.
- A private state directory holds preferences and imports separately from the selected album. Exiting revokes the pairing session and releases the screen inhibition request. Uninstall preserves the data directory.

The XPS prepares a runtime archive from committed files and checksum-verified ARM64 wheels. Node and Git are development tools. The tablet does not run the template or CI scripts.

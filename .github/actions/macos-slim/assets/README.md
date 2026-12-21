# macos-slim assets

- `wallpapers/Sonoma Abstract.jpg`  — macOS 14 default abstract colour-wave wallpaper (Sonoma Light),
  from `LAYTAT/macOS-Wallpapers` `14-Sonoma-Light.jpg`, resized to 3840x3840 JPEG q92. JPEG on purpose:
  macOS 14's WallpaperAgent failed to decode a 10-bit HEVC `.heic` of it (black desktop).
- `wallpapers/Sequoia Abstract.jpg` — macOS 15 Sequoia Light (`15-Sequoia-Light-6K.jpg`), 3840x3840 JPEG q92.
- `wallpapers/Tahoe Abstract.heic`  — macOS 26 Tahoe Light (`26-Tahoe-Light-6K.png`), encoded with
  `heif-enc -q 80` (10-bit HEVC).
- `wallpapers/reference_thumb.json` — 48x27 RGB PNG (base64) thumbnail of each wallpaper (centre 16:9
  crop). `slim.py` compares the desktop screenshot outside the centre dialog against it; the
  screenshot of the right release matches with diff < 1, a different release is > 80.
- `dock/dock14.plist`, `dock15.plist`, `dock26.plist` — cleaned `com.apple.dock.plist` with only
  Safari, System Settings, Downloads (no placeholders for deleted apps).
- `patch_recovery_9p.py` — patches the Apple Recovery DMG so rc.cdrom.sh mounts the virtio-9p share
  and runs `recovery/launch.sh` (the same patch used on the pod, two-pass so DiskArbitration is up).
- `recovery/launch.sh` — runs in Recovery: stages `slim.sh`, `final.sh`, the wallpaper, the cleaned
  Dock plist and `org.easyvm.slim.plist` into the Data volume, then shuts down.
- `final.sh` — runs in the slimmed system: sets the wallpaper via JXA as user 501, creates the last
  sealed boot snapshot (with the wallpaper Index.plist inside), removes itself, shuts down.

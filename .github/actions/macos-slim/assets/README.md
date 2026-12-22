# macos-slim assets

- `wallpapers/Sonoma Horizon.jpg`  — macOS 14 default landscape wallpaper (Sonoma), taken from the
  original macOS 14 disk (`macos14diag`) `System/Library/Desktop Pictures/.wallpapers/Sonoma Horizon/`
  (3840x2160 HEIC, 8-bit 4:2:0, 5,134,834 B, md5 59e892d1a28339d7e8446eb28946b649 - byte-identical
  to the macOS 15 copy), transcoded to JPEG q92. JPEG on purpose: in this QEMU VM macOS 14's
  WallpaperAgent cannot decode the HEIC ("Unsupported image url - image source failed to be
  created", black desktop; even the stock macOS 14 disk's own Sonoma.heic stays black).
- `wallpapers/Sequoia Sunrise.heic` — macOS 15 default landscape wallpaper (Sequoia Sunrise), taken
  from the original macOS 15 disk `System/Library/Desktop Pictures/.wallpapers/Sequoia Sunrise/`
  (3840x2160 HEIC, 8-bit 4:2:2, 6,089,113 B).
- `wallpapers/DefaultAerial.heic`   — macOS 26 default landscape wallpaper (Tahoe aerial), taken
  from the original macOS 26 disk `System/Library/Wallpapers/.default/`
  (3840x2160 HEIC, 8-bit 4:4:4, 6,591,062 B).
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

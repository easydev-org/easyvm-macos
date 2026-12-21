#!/bin/sh
# TRIM A BOOTED macOS 14 / 15 / 26 SYSTEM VOLUME, INSIDE THE GUEST, AS ROOT.
#
# Run through the reverse easyvm-agent (`/exec`) from slim.py after the disk was booted with the
# patched OpenCore boot.img (csr-active-config=0x87f + amfi_get_out_of_my_way=1).
#
# Steps (the recipe measured on the pod):
#   1  stop com.apple.mobile.softwareupdated FIRST. It reverts a broken-seal system volume to the
#      com.apple.os.update snapshot ~22 s after boot; left running it undoes every edit below.
#   2  mount the sealed system volume writable (nobrowse) at /private/tmp/slim
#   3  delete the bundled bloatware apps, Templates, man, vim
#   4  replace Desktop Pictures with the ONE static abstract wallpaper for this release
#   5  clean Data (sleepimage, caches, containers, Metadata, hibernate off, lock screen off)
#   6  create a new sealed snapshot with bless, tag it as the boot snapshot
#   7  install the cleaned Dock plist (Safari + System Settings + Downloads only)
#
# usage: slim.sh <14|15|26> <wallpaper-filename>
V="$1"
WP="$2"
LOG=/var/log/easyvm-slim.log
if [ -z "$V" ] || [ -z "$WP" ]; then
  echo "usage: slim.sh <14|15|26> <wallpaper-filename> (got V='$V' WP='$WP')" >> /var/log/easyvm-slim.log
  exit 1
fi
exec >>"$LOG" 2>&1
echo "=== slim start $(date) V=$V WP=$WP ==="
SD=/usr/local/lib/ssvtest
MNT=/private/tmp/slim

# 1 - softwareupdated must not revert the volume. It reverts a broken-seal system volume to the
# com.apple.os.update snapshot ~22 s after boot; launchd may restart it right after a kill (the
# disable only takes effect on the next boot), so keep killing it for the whole run.
/bin/launchctl bootout system/com.apple.mobile.softwareupdated 2>&1
/bin/launchctl disable system/com.apple.mobile.softwareupdated 2>&1
for p in $(/bin/ps ax -o pid,comm | /usr/bin/awk '/softwareupdated/{print $1}'); do
  /bin/kill -9 "$p" 2>/dev/null
done
( while :; do
    for p in $(/bin/ps ax -o pid,comm | /usr/bin/awk '/softwareupdated/{print $1}'); do
      /bin/kill -9 "$p" 2>/dev/null
    done
    /bin/sleep 1
  done ) >/dev/null 2>&1 &
KILLER=$!

# 2 - writable mount of the system volume. `umount /Volumes/Macintosh HD` can fail with Resource
# busy right after boot, which makes mount_apfs return 75; retry until the mount table shows the
# system volume at $MNT, and abort if it never does (a plain directory at $MNT would pass a touch
# test while being the Data volume, and the script would delete the wrong files).
/bin/mkdir -p "$MNT"
MOUNTED=0
for try in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
  /sbin/umount "/Volumes/Macintosh HD" 2>/dev/null
  /sbin/mount_apfs -o nobrowse,rw /dev/disk2s4 "$MNT" 2>&1
  rc=$?
  echo "mount attempt $try rc=$rc"
  if /sbin/mount | grep -q " on $MNT "; then
    MOUNTED=1
    break
  fi
  /bin/sleep 2
done
if [ "$MOUNTED" != "1" ]; then
  echo "SYSTEM VOLUME NOT MOUNTED - aborting"
  exit 1
fi
if ! /usr/bin/touch "$MNT/.wtest" 2>/dev/null; then
  echo "NOT WRITABLE - aborting"
  exit 1
fi
/bin/rm -f "$MNT/.wtest"
echo "--- snapshots before ---"
/usr/sbin/diskutil apfs listsnapshots /dev/disk2s4 2>&1 | grep -E "Name:|XID:|Will root|Purgeable"

# 3 - apps / templates / man / vim
for a in "App Store" "Apps" "Automator" "Books" "Calculator" "Calendar" "Chess" "Clock" "Contacts" \
  "Dictionary" "FaceTime" "FindMy" "Font Book" "Freeform" "Games" "Home" "Image Capture" \
  "Image Playground" "Journal" "Launchpad" "Mail" "Maps" "Messages" "Mission Control" "Music" "News" \
  "Notes" "Passwords" "Phone" "Photo Booth" "Photos" "Podcasts" "Preview" "QuickTime Player" \
  "Reminders" "Shortcuts" "Siri" "Stickies" "Stocks" "TV" "TextEdit" "Time Machine" "Tips" \
  "VoiceMemos" "Weather" "iPhone Mirroring"; do
  [ -d "$MNT/System/Applications/$a.app" ] && /bin/rm -rf "$MNT/System/Applications/$a.app" && echo "DEL $a"
done
for a in "Activity Monitor" "AirPort Utility" "Audio MIDI Setup" "Bluetooth File Exchange" \
  "Boot Camp Assistant" "ColorSync Utility" "Console" "Digital Color Meter" "Grapher" "Magnifier" \
  "Keychain Access" "Migration Assistant" "Print Center" "Screen Sharing" "Screenshot" \
  "Script Editor" "System Information" "VoiceOver Utility"; do
  [ -d "$MNT/System/Applications/Utilities/$a.app" ] && /bin/rm -rf "$MNT/System/Applications/Utilities/$a.app" && echo "DEL U/$a"
done
echo "CHECK apps: $(/bin/ls "$MNT/System/Applications" 2>&1 | tr '\n' ' ')"
for p in "System/Library/Templates" "usr/share/man" "usr/share/vim"; do
  [ -e "$MNT/$p" ] && /bin/rm -rf "$MNT/$p" && echo "DEL $p"
done
# iOSSupport (iOS app compatibility layer) is not needed in a VM.
[ -e "$MNT/System/iOSSupport" ] && /bin/rm -rf "$MNT/System/iOSSupport" && echo "DEL iOSSupport"
# VM-unneeded frameworks (Siri/avatar/slideshow/tone/screen-reader, Ruby, OpenCL, MetalPerformanceShaders,
# SoundAnalysis, PHASE, CreateML, handwriting/visual-intelligence). NOT touched: Vision, MediaAnalysis,
# VisionCore, TextRecognition, CVNLP, CoreFP, TTS, CoreEmoji, CoreImage, LinguisticData - deleting
# those broke WallpaperAgent decoding or mds_stores on the pod.
# The framework / optional-asset deletions below are skipped on macOS 14: with them removed,
# WallpaperAgent on 14 never paints the wallpaper (desktop stays black even though Index.plist is
# set); measured on the pod. 15 and 26 paint fine with them removed.
if [ "$V" != "14" ]; then
for p in \
  "System/Library/Frameworks/Ruby.framework" \
  "System/Library/Frameworks/OpenCL.framework" \
  "System/Library/Frameworks/MetalPerformanceShaders.framework" \
  "System/Library/Frameworks/SoundAnalysis.framework" \
  "System/Library/Frameworks/PHASE.framework" \
  "System/Library/Frameworks/CreateML.framework" \
  "System/Library/Frameworks/CreateMLComponents.framework" \
  "System/Library/PrivateFrameworks/SiriUI.framework" \
  "System/Library/PrivateFrameworks/AvatarKitContent.framework" \
  "System/Library/PrivateFrameworks/Slideshows.framework" \
  "System/Library/PrivateFrameworks/ToneLibrary.framework" \
  "System/Library/PrivateFrameworks/ScreenReader.framework" \
  "System/Library/PrivateFrameworks/CoreHandwriting.framework" \
  "System/Library/PrivateFrameworks/VisualIntelligence.framework" \
  "System/Library/PrivateFrameworks/FRC.framework" \
  "System/Library/PrivateFrameworks/ANSTKit.framework"; do
  [ -e "$MNT/$p" ] && /bin/rm -rf "$MNT/$p" && echo "DEL $p"
done
fi
# System/Library/AssetsV2 lives on the DATA volume (firmlink), NOT in the sealed System mount, so
# the $MNT checks below skip it. Delete the big optional mobile assets on the Data side too:
# dictionaries (1.3 GB), language fonts (1.0 GB), TTS/Spotlight/Preinstalled assets. Keep
# com_apple_MobileAsset_LinguisticData (deleting it crashed mds_stores on the pod).
for p in \
  "System/Library/AssetsV2/com_apple_MobileAsset_DictionaryServices_dictionaryOSX" \
  "System/Library/AssetsV2/com_apple_MobileAsset_Font7" \
  "System/Library/AssetsV2/com_apple_MobileAsset_TTSAXResourceModelAssets" \
  "System/Library/AssetsV2/PreinstalledAssetsV2" \
  "System/Library/AssetsV2/com_apple_MobileAsset_SpotlightResources"; do
  for base in "/System/Volumes/Data" "$MNT"; do
    if [ -e "$base/$p" ]; then
      /bin/rm -rf "$base/$p" && echo "DEL $base/$p"
    fi
  done
done
# Optional system assets that are safe to drop (measured on the pod): language font assets,
# Assistant, CoreImage filters, Perl, SpeechBase, Photos, Automator, ScreenReader,
# OnBoardingBundles, ImagingNetworks, QuickLook, Tcl. NOT touched: LinguisticData, Vision,
# MediaAnalysis, VisionCore, TextRecognition, CVNLP, CoreFP, TTS, GPU/Metal, Ruby, CreateML, PHASE,
# SoundAnalysis (deleting those broke mds_stores or WallpaperAgent decoding on the pod).
if [ "$V" != "14" ]; then
for p in \
  "System/Library/Assistant" \
  "System/Library/CoreImage" \
  "System/Library/Perl" \
  "System/Library/SpeechBase" \
  "System/Library/Photos" \
  "System/Library/Automator" \
  "System/Library/ScreenReader" \
  "System/Library/OnBoardingBundles" \
  "System/Library/ImagingNetworks" \
  "System/Library/QuickLook" \
  "System/Library/Tcl" \
  "Library/Documentation" "Library/WebServer" "Library/Ruby"; do
  [ -e "$MNT/$p" ] && /bin/rm -rf "$MNT/$p" && echo "DEL $p"
done
fi

# 4 - one static abstract wallpaper for this release
DP="$MNT/System/Library/Desktop Pictures"
if [ -d "$DP" ]; then
  /bin/rm -rf "$DP"/* "$DP"/.thumbnails "$DP"/.wallpapers "$DP"/.orderedPictures.plist 2>&1
  /bin/cp "$SD/wallpaper" "$DP/$WP" 2>&1 && echo "RESTORED $WP"
  /bin/ls -la "$DP" 2>&1
else
  echo "DP MISSING"
fi

# 5 - Data cleanup (live Data volume is mounted at /System/Volumes/Data)
/bin/rm -f /private/var/vm/sleepimage 2>&1 && echo "DEL sleepimage"
/usr/bin/pmset -a hibernatemode 0 2>&1
/usr/bin/plutil -replace 'Hibernate Mode' -integer 0 /Library/Preferences/com.apple.PowerManagement.plist 2>&1
/bin/rm -rf /private/var/db/uuidtext/dsc/* 2>/dev/null
/bin/rm -f /System/Library/Caches/com.apple.coresymbolicationd/data 2>/dev/null
/bin/rm -rf "$MNT/System/Library/Caches/com.apple.coresymbolicationd/data" 2>/dev/null
/usr/bin/plutil -replace autoLoginUserScreenLocked -bool NO /Library/Preferences/com.apple.loginwindow.plist 2>&1
/bin/rm -rf /Library/Caches/* /Users/admin/Library/Caches/* 2>&1
/bin/rm -rf /private/var/folders/*/*/C 2>/dev/null
/bin/rm -rf /Users/admin/Library/Metadata /Users/admin/Library/Stickers /Users/admin/Library/Finance \
  /Users/admin/Library/Trial 2>&1
/bin/rm -rf "/Users/admin/Library/Group Containers"/* "/Users/admin/Library/Containers"/* 2>&1
/bin/rm -rf "$MNT/System/Library/Caches"/* 2>/dev/null
/bin/sync; /bin/sync

# 6 - new sealed boot snapshot.
# The source disk may already carry several com.apple.bless.* snapshots; the NEW one is the highest
# XID, so pick that (picking head -1 retagged an old one and the real new snapshot was then deleted
# by step 6b, which reverted the volume to os.update).
/usr/sbin/bless --folder "$MNT/System/Library/CoreServices" --bootefi --create-snapshot 2>&1
echo "bless rc=$?"
T=/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_systemsnapshot
snap_list() {
  /usr/sbin/diskutil apfs listsnapshots /dev/disk2s4 2>/dev/null |
    awk '/Name:/{sub(/^.*Name:[[:space:]]*/,""); n=$1}
         /XID:/{sub(/^.*XID:[[:space:]]*/,""); x=$1; if(n!=""){print x" "n; n=""}}' | sort -n
}
C=$(snap_list | awk '$2 ~ /^com\.apple\.bless\./{print $2}' | tail -1)
echo "C=$C"
if [ -z "$C" ]; then
  echo "no new bless snapshot created; aborting"
  exit 1
fi
"$T" -r "$C" -v "$MNT" 2>&1
echo "retag rc=$?"
echo "--- snapshots after ---"
snap_list
BOOT=$(/usr/sbin/diskutil apfs listsnapshots /dev/disk2s4 2>/dev/null |
  awk '/Name:/{n=$2} /Will root/{print n}' | head -1)
echo "boot snapshot: $BOOT"
if [ "$BOOT" != "$C" ]; then
  echo "boot snapshot is not the new one ($C); refusing to delete anything"
  exit 1
fi

# 6b - delete every other snapshot (old os.update / old bless). They still reference the pre-trim
# system blocks, so leaving them keeps the disk bloated.
for S in $(snap_list | awk '{print $2}'); do
  [ "$S" = "$C" ] && continue
  /usr/sbin/diskutil apfs deleteSnapshot /dev/disk2s4 -name "$S" 2>&1
  echo "deleteSnapshot $S rc=$?"
done
echo "--- snapshots final ---"
snap_list
/bin/sync; /bin/sync

# 7 - cleaned Dock (Safari + System Settings + Downloads): replace admin's dock plist directly,
# exactly as done on the pod; the next login reads it.
if [ -f "$SD/dock.plist" ]; then
  /bin/cp -f "$SD/dock.plist" /Users/admin/Library/Preferences/com.apple.dock.plist 2>&1
  echo "dock cp rc=$?"
  /usr/sbin/chown 501:staff /Users/admin/Library/Preferences/com.apple.dock.plist 2>&1
  /bin/chmod 600 /Users/admin/Library/Preferences/com.apple.dock.plist 2>&1
  /usr/bin/plutil -p /Users/admin/Library/Preferences/com.apple.dock.plist 2>&1 | grep -iE "file-label" | head
fi

/sbin/umount "$MNT" 2>&1

# 7b - drop the Recovery system image (BaseSystem.dmg, 1.34 GB). OpenCore boot.img boots the normal
# system directly; the Recovery volume stays but no longer carries the 1.34 GB image (verified on the
# pod: normal boot still reaches the desktop). Keep the volume itself and its im4m tickets.
/bin/mkdir -p /private/tmp/rec
/sbin/mount_apfs -o nobrowse,rw /dev/disk2s3 /private/tmp/rec 2>&1
echo "mount recovery rc=$?"
if /sbin/mount | grep -q " on /private/tmp/rec "; then
  for f in BaseSystem.dmg BaseSystem.chunklist; do
    /usr/bin/find /private/tmp/rec -maxdepth 2 -name "$f" 2>/dev/null | while read -r f; do
      /bin/rm -f "$f" && echo "DEL recovery $f"
    done
  done
  /usr/bin/find /private/tmp/rec -maxdepth 2 -name ".diagnostics" -type d 2>/dev/null | while read -r d; do
    /bin/rm -rf "$d" && echo "DEL recovery $d"
  done
  /sbin/umount /private/tmp/rec 2>&1
else
  echo "recovery volume not mounted; skipping"
fi

# 8 - arm the final daemon for the next boot: it sets the wallpaper via JXA as user 501 and creates
# the last sealed boot snapshot (so the wallpaper Index.plist lives inside the boot snapshot).
/bin/rm -f /Library/LaunchDaemons/org.easyvm.slim.plist 2>&1
cat > /Library/LaunchDaemons/org.easyvm.final.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>org.easyvm.final</string>
    <key>ProgramArguments</key>
    <array><string>/bin/sh</string><string>$SD/final.sh</string><string>$WP</string></array>
    <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
/bin/chmod 644 /Library/LaunchDaemons/org.easyvm.final.plist 2>&1
/usr/sbin/chown 0:0 /Library/LaunchDaemons/org.easyvm.final.plist 2>&1
/bin/sync; /bin/sync
/bin/kill "$KILLER" 2>/dev/null
echo "=== slim done $(date) ==="
/sbin/shutdown -h now

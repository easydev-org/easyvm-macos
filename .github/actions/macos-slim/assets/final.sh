#!/bin/sh
# Runs in the slimmed normal system (LaunchDaemon org.easyvm.final, RunAtLoad) as root, once per
# boot until the wallpaper has been confirmed by the host:
#   1. wait for the desktop session (Dock + WallpaperAgent running)
#   2. set the wallpaper with JXA as user 501 (NSWorkspace.setDesktopImageURL)
#   3. first run (Phase C): leave the daemon armed so Phase D runs it again right after boot -
#      WallpaperAgent only rebuilds the wallpaper when it sees a state CHANGE; an Index.plist that
#      is already in place at boot is treated as "unchanged" and the desktop stays black on 14/26.
#   4. second run (Phase D): the host screenshots the desktop, then sends ACPI powerdown; this
#      script removes the daemon + payload and exits without shutting down.
# usage: final.sh <wallpaper-filename>
WP="$1"
LOG=/var/log/easyvm-slim.log
exec >>"$LOG" 2>&1
if [ -z "$WP" ]; then
  echo "final.sh: empty wallpaper name; aborting" >> "$LOG"
  exit 1
fi
echo "=== final start $(date) WP=$WP ==="
SD=/usr/local/lib/ssvtest
COUNT_FILE=/private/var/db/.easyvm-final-runs
RUNS=0
[ -f "$COUNT_FILE" ] && RUNS=$(/bin/cat "$COUNT_FILE" 2>/dev/null || echo 0)
RUNS=$((RUNS + 1))
echo "$RUNS" > "$COUNT_FILE"

# wait for the desktop session: Dock and WallpaperAgent must be running
n=0
while [ "$n" -lt 90 ]; do
  if /usr/bin/pgrep -x Dock >/dev/null 2>&1 && /usr/bin/pgrep -x WallpaperAgent >/dev/null 2>&1; then
    break
  fi
  n=$((n + 1))
  /bin/sleep 2
done
echo "session ready after $((n * 2))s (run $RUNS)"
/bin/sleep 20

# set_wp <path>: set the desktop image for the main screen as user 501. NSWorkspace treats setting the
# SAME image as a no-op, so final.sh alternates between a scratch copy and the target to guarantee a
# state change on every attempt (WallpaperAgent only rebuilds its timeline on a change).
set_wp() {
  /bin/launchctl asuser 501 /usr/bin/osascript -l JavaScript -e "
ObjC.import('AppKit');
var url = \$.NSURL.fileURLWithPath('$1');
var ws = \$.NSWorkspace.sharedWorkspace;
var ok = ws.setDesktopImageURLForScreenOptionsError(url, \$.NSScreen.mainScreen, \$({}), null);
console.log('setDesktopImageURL ok=' + ok);
" 2>&1
}
# On run 2 (Phase D) wait a bit longer so the desktop is fully up before setting the wallpaper;
# a set that lands too early after login is lost (desktop stays black).
[ "$RUNS" -ge 2 ] && /bin/sleep 30
# Set it, then retry every 10s until WallpaperAgent logs a timeline rebuild (or 12 attempts). On a
# fast runner the first set can land before the session is ready; restarting WallpaperAgent once in
# the middle gives it a fresh state so the next set is a change.
/bin/cp -f "/System/Library/Desktop Pictures/$WP" /private/tmp/.easyvm-scratch.jpg 2>/dev/null
/bin/chmod 644 /private/tmp/.easyvm-scratch.jpg 2>/dev/null
attempt=0
while [ "$attempt" -lt 12 ]; do
  attempt=$((attempt + 1))
  if [ $((attempt % 2)) -eq 1 ]; then
    set_wp "/private/tmp/.easyvm-scratch.jpg"
  else
    set_wp "/System/Library/Desktop Pictures/$WP"
  fi
  /bin/sleep 6
  # look for a fresh "Create new wallpaper in runtime" entry for our file in the last 10s
  if /usr/bin/log show --last 10s --style compact --predicate 'process == "WallpaperAgent"' 2>/dev/null | /usr/bin/grep -q "Create new wallpaper in runtime.*$WP"; then
    echo "wallpaper resolved (attempt $attempt)"
    break
  fi
  if [ "$attempt" -eq 4 ] || [ "$attempt" -eq 8 ]; then
    /bin/launchctl asuser 501 /usr/bin/killall WallpaperAgent 2>/dev/null || :
    /bin/sleep 6
  fi
done
# finish on the TARGET wallpaper (odd attempts set the scratch copy) and give it time to render
set_wp "/System/Library/Desktop Pictures/$WP"
/bin/sleep 15
/bin/rm -f /private/tmp/.easyvm-scratch.jpg
sleep 6
/usr/bin/plutil -p "/Users/admin/Library/Application Support/com.apple.wallpaper/Store/Index.plist" 2>&1 | grep -iE 'relative|Provider' | head -8
# evidence: copy the guest logs + Index.plist into the 9p share (best effort)
/bin/mkdir -p /tmp/slimshare 2>/dev/null
if /sbin/mount_9p installstate >/dev/null 2>&1; then
  /bin/cp -f "$LOG" /Volumes/installstate/guest-final.log 2>/dev/null || :
  /bin/cp -f "/Users/admin/Library/Application Support/com.apple.wallpaper/Store/Index.plist" /Volumes/installstate/guest-Index.plist 2>/dev/null || :
  /bin/cp -f "$SD/slim.sh" /Volumes/installstate/guest-slim.sh 2>/dev/null || :
  /usr/bin/log show --last 5m --style compact --predicate 'process CONTAINS "Wallpaper"' 2>/dev/null > /Volumes/installstate/guest-wallpaper.log || :
  /sbin/umount /Volumes/installstate 2>/dev/null || :
fi

if [ "$RUNS" -ge 2 ]; then
  # Phase D: the host screenshots the desktop, then powers the guest down. Clean up and exit.
  echo "--- final cleanup (run $RUNS) ---"
  /bin/rm -rf "$SD" 2>/dev/null
  /bin/rm -f /Library/LaunchDaemons/org.easyvm.final.plist 2>&1
  /bin/rm -f "$COUNT_FILE" 2>/dev/null
  /bin/sync; /bin/sync
  echo "=== final done $(date) (run $RUNS) ==="
  exit 0
fi

# First run (Phase C): final space reclaim on the Data volume.
echo "--- final reclaim ---"
/sbin/umount "/Volumes/Macintosh HD" 2>/dev/null
/bin/mkdir -p /private/tmp/final
/sbin/mount_apfs -o nobrowse,rw /dev/disk2s4 /private/tmp/final 2>&1
/usr/bin/touch /private/tmp/final/.wtest && /bin/rm -f /private/tmp/final/.wtest && echo WRITABLE
/usr/bin/pmset -a hibernatemode 0 2>&1
/usr/bin/plutil -replace 'Hibernate Mode' -integer 0 /Library/Preferences/com.apple.PowerManagement.plist 2>&1
/bin/rm -f /private/var/vm/sleepimage 2>&1 && echo "DEL sleepimage"
/bin/rm -rf /private/var/db/uuidtext/dsc/* 2>/dev/null
/bin/rm -rf /private/var/db/uuidtext/* 2>/dev/null
/bin/rm -f /System/Library/Caches/com.apple.coresymbolicationd/data 2>/dev/null
/bin/rm -rf /private/tmp/final/System/Library/Caches/com.apple.coresymbolicationd/data 2>/dev/null
/bin/rm -rf /Library/Caches/* /Users/admin/Library/Caches/* 2>/dev/null
/bin/rm -rf /private/var/folders/*/*/C 2>/dev/null
/bin/rm -rf /private/tmp/final/System/Library/Caches/* 2>/dev/null
/bin/df -h / | tail -1
/sbin/umount /private/tmp/final 2>&1
/bin/sync; /bin/sync
echo "=== final done $(date) (run $RUNS) ==="
/sbin/shutdown -h now

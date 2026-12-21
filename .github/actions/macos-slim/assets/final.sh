#!/bin/sh
# Runs once in the slimmed normal system (LaunchDaemon org.easyvm.final, RunAtLoad) as root:
#   1. wait for the desktop session
#   2. set the wallpaper with JXA as user 501 (NSWorkspace.setDesktopImageURL)
#   3. remove the temporary daemon + payload, power the guest off
# The wallpaper file itself is already inside the sealed boot snapshot created by slim.sh (Phase B);
# Index.plist lives on the Data volume, which is not part of the system snapshot.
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
sleep 30
/bin/launchctl asuser 501 /usr/bin/osascript -l JavaScript -e "
ObjC.import('AppKit');
var url = \$.NSURL.fileURLWithPath('/System/Library/Desktop Pictures/$WP');
var ws = \$.NSWorkspace.sharedWorkspace;
var ok = ws.setDesktopImageURLForScreenOptionsError(url, \$.NSScreen.mainScreen, \$({}), null);
console.log('setDesktopImageURL ok=' + ok);
" 2>&1
sleep 4
/usr/bin/plutil -p "/Users/admin/Library/Application Support/com.apple.wallpaper/Store/Index.plist" 2>&1 | grep -iE 'relative|Provider' | head -8

# 4. final space reclaim on the Data volume. Booting into this system re-created the 2 GiB
# sleepimage and the debugging symbol caches, which is why the disk was still ~17 GiB after Phase B.
#   * disable hibernation (pmset -a hibernatemode 0 + the PowerManagement plist) and delete the
#     sleepimage so the next boot does not recreate it
#   * drop the uuidtext/dsc and coresymbolicationd debug caches
#   * drop caches once more (this boot re-populated them)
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

/bin/rm -rf "$SD" 2>/dev/null
/bin/rm -f /Library/LaunchDaemons/org.easyvm.final.plist 2>&1
/bin/sync; /bin/sync
echo "=== final done $(date) ==="
/sbin/shutdown -h now

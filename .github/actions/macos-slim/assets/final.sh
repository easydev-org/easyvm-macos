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
/bin/rm -rf "$SD" 2>/dev/null
/bin/rm -f /Library/LaunchDaemons/org.easyvm.final.plist 2>&1
/bin/sync; /bin/sync
echo "=== final done $(date) ==="
/sbin/shutdown -h now

#!/bin/sh
# Runs inside macOS Recovery (patched rc.cdrom.sh mounts the 9p share and execs this script).
# Stages the slim LaunchDaemon + payload into "Macintosh HD - Data", reports to the share and
# shuts the guest down so the host boots the normal system.
SHARE=/Volumes/installstate
exec >>/tmp/launch.log 2>&1
echo "LAUNCH $(date) $(uname -n)"
if [ -e "$SHARE/STAGE_SLIM_STAGE" ]; then
  {
    echo "=== STAGE_SLIM_STAGE ==="
    /usr/bin/csrutil status 2>&1
    /usr/bin/csrutil authenticated-root status 2>&1
    /usr/bin/csrutil disable 2>&1; echo "csrutil disable rc=$?"
    /usr/bin/csrutil authenticated-root disable 2>&1; echo "auth-root disable rc=$?"
    /usr/sbin/diskutil mount "Macintosh HD - Data" 2>&1 >/dev/null
    sleep 2
    DV="/Volumes/Macintosh HD - Data"
    SDIR="$DV/usr/local/lib/ssvtest"
    DAEMONS="$DV/Library/LaunchDaemons"
    /bin/mkdir -p "$SDIR"
    for f in slim.sh wallpaper dock.plist final.sh; do
      /bin/cp -f "$SHARE/$f" "$SDIR/$f" 2>&1
    done
    /bin/chmod 755 "$SDIR/slim.sh" "$SDIR/final.sh" 2>&1
    /usr/sbin/chown 0:0 "$SDIR/slim.sh" "$SDIR/final.sh" "$SDIR/wallpaper" "$SDIR/dock.plist" 2>&1
    SPEC=$(/bin/cat "$SHARE/STAGE_SLIM_STAGE" 2>/dev/null | /usr/bin/tr -d '\r\n')
    SV=$(echo "$SPEC" | /usr/bin/cut -d'|' -f1)
    SW=$(echo "$SPEC" | /usr/bin/cut -d'|' -f2)
    echo "daemon args: V=$SV WP=$SW"
    cat > "$DAEMONS/org.easyvm.slim.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>org.easyvm.slim</string>
    <key>ProgramArguments</key>
    <array><string>/bin/sh</string><string>/usr/local/lib/ssvtest/slim.sh</string><string>$SV</string><string>$SW</string></array>
    <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
    /usr/sbin/chown 0:0 "$DAEMONS/org.easyvm.slim.plist" 2>&1
    /bin/chmod 644 "$DAEMONS/org.easyvm.slim.plist" 2>&1
    /bin/ls -la "$SDIR" "$DAEMONS/org.easyvm.slim.plist" 2>&1
    /bin/sync; /bin/sync; sleep 2
    echo "STAGE_SLIM_STAGE-DONE"
  } >> "$SHARE/m14.log" 2>&1
  /sbin/shutdown -h now
  exit 0
fi
/sbin/shutdown -h now
exit 0

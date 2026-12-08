#!/bin/sh
# FIRST BOOT of the freshly installed macOS: install OUR agent, then get out of the way.
#
# = WHEN IT RUNS =========================================================================
#
# `org.easyvm.firstboot.plist` is a LaunchDaemon staged into the target volume by Recovery's
# `launch.sh`. launchd runs it as root during boot, BEFORE anyone logs in - which is exactly what
# "the agent must be running whether or not a human is present" requires.
#
# = WHY IT RE-EXECS ITSELF ==============================================================
#
# The account does not exist yet when the very first boot starts: Recovery wrote the user record, but
# the directory service has to come up before `launchd` can finish. A LaunchDaemon that runs too
# early would fail to find its tools. So this waits for `/usr/bin/curl` and a working user database,
# then installs the agent. The daemon is removed at the end so it never runs twice.

set -u
PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin
export PATH

LABEL=org.easyvm.firstboot
SHARE="${SHARE:-http://172.30.0.1:8080/shared}"
BASE="/Library/Application Support/easyvm"
DAEMON="/Library/LaunchDaemons/$LABEL.plist"
AGENT=/usr/local/bin/easyvm-agent
AGENT_LABEL=org.easyvm.agent
AGENT_PLIST=/Library/LaunchDaemons/$AGENT_LABEL.plist
LOG=/var/log/easyvm-firstboot.log

mkdir -p /var/log 2>/dev/null || :
echo "=== easyvm firstboot $(date) ===" >> "$LOG"
# EARLY ON-DISK MARKER: proves the daemon RAN even if every later step fails. Written to the Data
# volume (this script runs inside the installed system) so it can be read back from the disk image.
: > /private/var/db/.easyvm-firstboot-ran 2>/dev/null || :
date > /private/var/db/.easyvm-firstboot-ran 2>/dev/null || :

log() { echo "[firstboot] $*" >> "$LOG"; }

# ALSO ECHO TO THE FILE-BACKED SERIAL, so Phase D (which launches this installed system with a
# `-chardev file,...,path=dbg-d.log` serial) can read the log from the host even when the agent never
# dials in. The device name varies (/dev/cu.serial1, /dev/tty.serial1...); pick the first that exists.
# LOG TO THE FILE ONLY. THE OLD slog ALSO WROTE TO /dev/cu.serial* for Phase-D diagnostics, but a
# write to a serial device with no reader can BLOCK, and MEASURED it wedged the daemon between
# "agent installed" and writing the agent's LaunchDaemon (agent binary present, plist MISSING) - so the
# agent never started. The serial channel is not worth that risk; the on-disk log is enough.
slog() { echo "[firstboot] $*" >> "$LOG"; }

# BEACON FIRST, so a boot PROVES this daemon ran even if everything after it fails. The share is the
# daemon's HTTP /shared/ (the only channel reachable from the installed system); a POST of a marker
# file is a 200 the host can read back. This also tells us the timing the daemon starts at.
BEACON="firstboot-$(date +%s)"
printf '%s\n' "FIRSTBOOT-BEACON $BEACON" > /tmp/fb-beacon 2>/dev/null || :
curl -fsS --max-time 10 -X POST --data-binary "BEACON $BEACON $(date)" "$SHARE/firstboot-beacon" >/dev/null 2>&1 || \
    echo "beacon POST failed" >> "$LOG"

# SUPPRESS SETUP ASSISTANT AS EARLY AS WE CAN: this daemon runs before the loginwindow/Setup Assistant
# session, so writing .AppleSetupDone here (on the DATA volume, at runtime) is what actually skips it.
mkdir -p /private/var/db 2>/dev/null || :
: > /private/var/db/.AppleSetupDone 2>/dev/null && log "wrote .AppleSetupDone at first boot" || :
chmod 0644 /private/var/db/.AppleSetupDone 2>/dev/null || :

# the share may not be up at the first instant of the first boot either. IT IS NOW OPTIONAL: every
# file this daemon needs is staged LOCALLY into /Library/Application Support/easyvm by the Recovery
# FINALIZE pass, so a missing share must NEVER stop the agent from starting. (Previously this
# `exit 1`d before installing the agent whenever http://172.30.0.1:8080 was slow/unreachable at first
# boot - which is exactly why the agent never connected even though the payload was on disk.)
log "checking the share (optional)"
if ! curl -fsS --max-time 6 -o /dev/null "$SHARE/m14.log" 2>/dev/null; then
    log "share not reachable yet; continuing with LOCAL staged files only"
fi

# THE AGENT, staged into the target by launch.sh (self-contained - no HTTP share dependency).
#
# /usr/local/bin DOES NOT EXIST ON A FRESH macOS. MEASURED from the booted disk: the daemon RAN
# (.easyvm-firstboot-ran + /var/log/easyvm-firstboot.log both exist) but the agent never appeared.
# `mv $AGENT.new /usr/local/bin/easyvm-agent` fails with "No such file or directory" when the
# directory is missing, and the old code then `exit 1`ed - so the agent was never installed and never
# dialed in. Create the directory first; this is the difference between an agent and a login screen.
/bin/mkdir -p /usr/local/bin 2>/dev/null || :
slog "installing the agent from $BASE"
if [ -f "$BASE/easyvm-agent-macos-amd64" ]; then
    cp "$BASE/easyvm-agent-macos-amd64" "$AGENT.new" || { slog "agent copy failed"; exit 1; }
else
    # fall back to the HTTP share, for a disk whose target staging predated this change
    curl -fsS --max-time 60 "$SHARE/easyvm-agent-macos-amd64" -o "$AGENT.new" || {
        slog "agent not staged and HTTP download failed"; exit 1; }
fi
chmod 755 "$AGENT.new"
mv "$AGENT.new" "$AGENT" || { slog "cannot place the agent"; exit 1; }
slog "agent installed at $AGENT"

# THE AGENT'S OWN LAUNCHDAEMON - AND IT DIALS OUT, IT DOES NOT LISTEN ==================
#
# `easyvm-agent` serves /healthz, /info and /exec, but the pipeline is NAT-only: nothing outside can
# open a connection INTO the guest. So the agent takes `-connect 172.30.0.1:47590` and opens ONE
# outbound connection to the daemon's bridge listener at boot (reverse.go in the daemon owns the
# accept side). `-port` would make it LISTEN inside the guest, which NAT cannot reach - that is the
# shape this leg must not use. The address is the daemon's bridge, the same one the guest fetched
# this script from.
cat > "$AGENT_PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>${AGENT_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${AGENT}</string>
        <string>-connect</string>
        <string>172.30.0.1:47590</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardOutPath</key><string>/var/log/easyvm-agent.log</string>
    <key>StandardErrorPath</key><string>/var/log/easyvm-agent.log</string>
</dict>
</plist>
PLIST
chown 0:0 "$AGENT_PLIST"
chmod 644 "$AGENT_PLIST"
slog "agent LaunchDaemon written"

# START THE AGENT - THREE WAYS, so one failure does not mean "no agent" ==================
#
# 1) launchctl bootstrap (system domain) is the clean way; it can fail VERY early in first boot while
#    the system domain is still coming up, hence the retries.
# 2) launchctl load -w is the legacy spelling, still accepted.
# 3) A direct `nohup … &` as root - NOT tied to login and NOT tied to launchd - guarantees the agent
#    process exists even if both launchctl calls fail. The agent's own reconnect loop keeps dialing.
# MEASURED need: the daemon ran but no agent appeared; the missing piece was the spawn, so we make the
# spawn impossible to miss.
n=0
while [ "$n" -lt 10 ]; do
    if launchctl bootstrap system "$AGENT_PLIST" 2>>"$LOG"; then slog "agent bootstrapped (system)"; break; fi
    if launchctl load -w "$AGENT_PLIST" 2>>"$LOG"; then slog "agent loaded (-w)"; break; fi
    n=$((n + 1)); sleep 2
done
# Direct fallback (idempotent with KeepAlive: two instances is harmless, the daemon accepts one dial).
if ! pgrep -f "easyvm-agent" >/dev/null 2>&1; then
    slog "launchctl did not start the agent; launching it directly"
    /usr/bin/nohup "$AGENT" -connect 172.30.0.1:47590 >>/var/log/easyvm-agent.log 2>&1 &
fi
slog "agent start attempted"

# = INSTALL skipsetup.pkg AT FIRST BOOT, WHERE SystemVersion.plist EXISTS ================
#
# MEASURED (packages.log at USR1): skipsetup.pkg's postinstall printed
#     "SystemVersion.plist unavailable; skipping Setup Assistant preferences"
# - at install time the version plist is not there yet, so it only wrote .AppleSetupDone/.skipbuddy
# and SKIPPED the com.apple.SetupAssistant preference, and Setup Assistant still launched. At the real
# first boot SystemVersion.plist EXISTS, so installing skipsetup.pkg HERE writes the preference and
# finishes the suppression before the Setup Assistant session begins (a LaunchDaemon runs first).
if [ -f "/Library/Application Support/easyvm/skipsetup.pkg" ]; then
    log "installing skipsetup.pkg at first boot (SystemVersion now present)"
    /usr/sbin/installer -pkg "/Library/Application Support/easyvm/skipsetup.pkg" -target / -verboseR >>"$LOG" 2>&1 \
        && log "skipsetup.pkg installed" || log "WARN skipsetup.pkg failed (continuing)"
fi

# = INSTALL THE ADMIN ACCOUNT PACKAGE (dockur's admin.pkg) ==============================
#
# MEASURED: admin.pkg CANNOT run at install/prepare time - its postinstall fails "local user database
# is missing" because macOS creates /private/var/db/dslocal during FIRST BOOT, not while startosinstall
# prepares. So launch.sh stages admin.pkg into the target and THIS first-boot daemon installs it, AFTER
# waiting for the directory-service database to appear. This is dockur/macos's exact split.
USER_DIR="/private/var/db/dslocal/nodes/Default/users"
ADMIN_GROUP="/private/var/db/dslocal/nodes/Default/groups/admin.plist"
slog "waiting for the local user database (agent starts regardless)"
n=0
while [ ! -d "$USER_DIR" ] || [ ! -f "$ADMIN_GROUP" ]; do
    n=$((n + 1))
    if [ "$n" -ge 150 ]; then
        # DO NOT exit: the AGENT does not need a user account. A missing user DB must never keep the
        # agent from starting - that was the old failure (exit 1 here = login screen with no agent).
        log "user database did not appear in time; installing the agent and skipping the account"
        break
    fi
    sleep 2
done
if [ -d "$USER_DIR" ] && [ -f "$ADMIN_GROUP" ] && [ -f "$BASE/admin.pkg" ]; then
    log "installing admin.pkg"
    if /usr/sbin/installer -pkg "$BASE/admin.pkg" -target / -verboseR >>"$LOG" 2>&1; then
        log "admin.pkg installed"
    else
        log "ERROR: admin.pkg failed (continuing to install the agent anyway)"
    fi
else
    log "no admin.pkg staged; skipping account creation"
fi

# ENSURE THE AGENT IS STILL RUNNING after the account work (admin.pkg's installer can be slow or
# re-run launchd), and do NOT remove the setup daemon unless the agent is genuinely alive - keeping
# the daemon means a later boot retries.
if ! pgrep -f "easyvm-agent" >/dev/null 2>&1; then
    slog "agent not running after account step; relaunching directly"
    /usr/bin/nohup "$AGENT" -connect 172.30.0.1:47590 >>/var/log/easyvm-agent.log 2>&1 &
    sleep 2
fi
if ! pgrep -f "easyvm-agent" >/dev/null 2>&1; then
    slog "agent STILL not running; keeping the first-boot daemon for the next boot"
    exit 1
fi
slog "agent is running"

# report success to the share FIRST, then remove ourselves so a failure keeps the daemon for a retry
curl -fsS --max-time 5 -X POST --data-binary "AGENT_OK" "$SHARE/m14.log" >/dev/null 2>&1 || :
slog "done; removing the first-boot daemon"
launchctl bootout system "$DAEMON" 2>> "$LOG" || :
rm -f "$DAEMON"
rm -rf "$BASE"
exit 0

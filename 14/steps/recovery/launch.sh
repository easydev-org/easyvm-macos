#!/bin/sh
# THE UNATTENDED macOS 14 INSTALL, run INSIDE macOS Recovery.
#
# = HOW IT GETS HERE =====================================================================
#
# `patch-recovery.py` rewrites two blocks in the Recovery image:
#
#   rc.cdrom.sh's first comment block  ->  fetch this file over HTTP and run it
#   /usr/libexec/recoveryosd           ->  /private/etc/rc.cdrom.sh
#
# So Recovery never draws its menu: at the moment it would, it runs THIS script instead. The channel
# is the daemon's HTTP share - the same `http://172.30.0.1:8080/shared/<name>` a Windows leg's guest
# fetches its agent from - so nothing in here needs virtio-9p, a mounted share or a login.
#
# = WHAT IT DOES, IN ORDER ===============================================================
#
#   1  wait for the share to answer, and for `startosinstall` to exist
#   2  pick the target disk: the largest WRITABLE physical disk >= 16 GiB
#   3  erase it as APFS "Macintosh HD"
#   4  startosinstall --agreetolicense, which copies macOS and REBOOTS
#   5  at the end of startosinstall's PREPARE phase (target still mounted) install the
#      "skip Setup Assistant" + "first boot" payloads directly into the target volume
#
# = WHY `--pidtosignal` IS THE WHOLE TRICK ===============================================
#
# `startosinstall` prepares the install, then waits out `--rebootdelay` before rebooting. It sends
# `SIGUSR1` to the PID given by `--pidtosignal` the moment preparing is DONE - and at that moment the
# target volume is STILL MOUNTED and writable. That is the only window in which a script running in
# Recovery can put files into the system that is about to boot. Signalling back shortens the wait, so
# the install reboots as soon as our payload is in place instead of sitting for five minutes.
#
# = WHY WE WRITE FILES INSTEAD OF INSTALLING PACKAGES ====================================
#
# dockur/macos installs `skipsetup.pkg` and `admin.pkg` through Apple's `installer`. That needs a
# signed-style flat package built with `xar`, and it runs Apple's own postinstall in a sandbox. This
# repository's rule is that ONE TAG IS ONE FILE and that we do not depend on tools the runner lacks -
# so the same result is reached by writing the exact files those packages would have written:
#
#   .AppleSetupDone            Setup Assistant never launches
#   .skipbuddy                 the first login does not re-open the assistant
#   dslocal user record        an administrator exists before anyone logs in
#   /etc/kcpassword + autoLoginUser   the desktop is reached with no one typing
#
# Each is a plain file on a mounted volume; no package, no xar, no signature.

set -u
PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin
export PATH

# = THE SHARE IS A virtio-9p MOUNT, NOT HTTP. THIS IS THE WHOLE FIX. ==================
#
# MEASURED through Recovery's own Terminal, exhaustively: `/etc/rc.cdrom.sh` runs as an EXTREMELY
# EARLY launchd job in which only shell builtins are reliable - `touch`, `curl`, `nohup` and
# `launchctl submit` are all absent or not ready, anything long blocks the network from ever coming
# up, and anything backgrounded is reaped when the job exits. HTTP-share + spawn-here cannot work
# there. dockur/macos uses virtio-9p instead, because `mount_9p` is a KERNEL mount that is available
# this early and needs none of that. That is why the bootstrap mounts `installstate` and execs THIS
# script off it - so by the time we run, the share is a mounted directory at /Volumes/installstate.
#
# Everything below reads from and writes to that directory with plain `cp`/`echo >>`, no network.
SHARE="${SHARE:-/Volumes/installstate}"
LOG=/tmp/easyvm-install.log

# = HEARTBEAT FIRST, BEFORE ANY REDIRECT: proves launch.sh RAN and the 9p mount is WRITABLE =====
#
# If this line reaches the host, then `mount_9p` succeeded, `/Volumes/installstate` is writable, and
# our script is executing - so any later silence is a DA/disk problem, not a 9p or boot problem. If
# it does NOT reach the host, the failure is upstream: the guest never mounted, or the bootstrap
# never exec'd us. That distinction is exactly what one runner run needs to tell apart.
echo "LAUNCH-START $(date) $(uname -n)" >> "$SHARE/m14.log" 2>/dev/null || :
# also to the console, so even if 9p write failed the serial log shows we ran.
echo "[launch] start $(date)" > /dev/console 2>/dev/null || :

# = /tmp, NOT /var/log: /var/log IS NOT GUARANTEED WRITABLE IN THIS RECOVERY ==========
#
# MEASURED: with `LOG=/var/log/...`, `exec >> "$LOG" 2>&1` at the top of this script can fail on a
# read-only /var, which kills the whole script BEFORE it ever curls the share - which is exactly the
# shape seen (guest up, network pingable, host share answers 200, and NOT ONE request arrives).
# /tmp is a tmpfs in Recovery and is always writable, so the log goes there.
STATE=/tmp/easyvm-install.state
TARGET_NAME="Macintosh HD"
TARGET_VOL="/Volumes/$TARGET_NAME"
MIN_BYTES=$((16 * 1024 * 1024 * 1024))

# THE ADMIN ACCOUNT. Its password is typed at nobody, because the system logs in automatically; it
# exists so that a human CAN log in, and so the first-boot daemon has a real account to install into.
ADMIN_USER="${ADMIN_USER:-admin}"
ADMIN_PASS="${ADMIN_PASS:-admin}"

exec >> "$LOG" 2>&1
echo "=== easyvm install starting $(date) ==="

# = EVERY DIAGNOSTIC GOES TO THE LOG AND THE CONSOLE, NEVER TO STDOUT ==================
#
# MEASURED while testing this script: `pick_disk` returns a disk through `$(...)`, and a `say` that
# echoed to STDOUT put "[install] candidate ..." INTO that return value - so `diskutil eraseDisk` was
# handed a sentence instead of `/dev/disk9`. The console and the log are where a human looks; stdout
# belongs to whatever this shell is being asked for. `>&2` is the difference between a script that
# works and one whose every helper's logging corrupts its every helper's result.
say() { echo "[install] $*" >&2; echo "[install] $*" > /dev/console 2>/dev/null || :; }

report() {
    # Append a line to the share's status file, which the host reads. No network: it is a 9p
    # directory, so `>>` is all it takes. Also echoed to the local log.
    echo "[report] $1" >&2
    echo "$1" >> "$SHARE/m14.log" 2>/dev/null || :
}

fail() {
    say "ERROR: $*"
    report "FAILED $*"
    echo failed > "$STATE"
    # No fallback exec: /usr/libexec/recoveryosd does not exist in this Recovery (measured), and the
    # bootstrap `exec`ed US, so this process IS the recoveryosd job. Just exit with a failure code;
    # the host sees the FAILED line on the 9p share.
    exit 1
}

# = 1 - WAIT FOR startosinstall =========================================================
#
# THE SHARE IS ALREADY MOUNTED (the bootstrap mounted it and exec'd this script off it), so there is
# no share to wait for - only the installer app, which is mounted from the Recovery BaseSystem and
# can take a few seconds.

find_startosinstall() {
    for f in /Volumes/*/Install\ macOS*.app/Contents/Resources/startosinstall \
             /Install\ macOS*.app/Contents/Resources/startosinstall \
             /Applications/Install\ macOS*.app/Contents/Resources/startosinstall; do
        [ -x "$f" ] && { printf '%s\n' "$f"; return 0; }
    done
    return 1
}

say "waiting for startosinstall"
n=0
S=""
while :; do
    S=$(find_startosinstall) && break
    n=$((n + 1))
    [ "$n" -ge 120 ] && fail "startosinstall never appeared"
    sleep 2
done
say "using $S"

# = THE FLAGS ARE CHECKED AGAINST WHAT THIS RECOVERY'S startosinstall ACTUALLY HAS ====
#
# MEASURED on this leg's own Recovery image (macOS 14 Sonoma), by dumping `startosinstall --usage`
# to the share from a booted image. It lists:
#
#     --agreetolicense  --rebootdelay  --pidtosignal  --eraseinstall  --newvolumename
#     --installpackage  --user  --stdinpass  ...
#
# and it does NOT list `--nointeraction` - a flag dockur/macos passes, and the ONE this file first
# required. A requirement for a flag the installer does not have is a leg that fails before it starts;
# the same boot proved it, which is why the check is now ONLY for the flags the usage output names.
#
# `--nointeraction` is unnecessary here anyway: every flag below is non-interactive by construction
# (`--agreetolicense` agrees, `--pidtosignal` names where to signal, `--volume` names the target).
USAGE=$("$S" --usage 2>&1 || :)
for flag in --agreetolicense --pidtosignal --rebootdelay; do
    printf '%s\n' "$USAGE" | grep -q -- "$flag" || fail "startosinstall lacks $flag"
done
say "startosinstall has every flag this leg needs"

# = 2 - PICK THE TARGET DISK ============================================================
#
# = MEASURED ON THE MANUAL WALK OF THIS SAME IMAGE =====================================
#
# The target is `Apple Inc. VirtIO Block Media` / `Uninitialized` / `85.9 GB` / `disk0`, and the
# recovery media is the USB volume `disk2s1`. So the rule is: among the PHYSICAL disks, take the
# largest one that is WRITABLE and at least 16 GiB. That excludes both decoys - OpenCore's `boot.img`
# (268 MB) and the read-only recovery USB - without naming a disk number, which changes between boots.
#
# = AND IT PRINTS WHAT IT REJECTED =====================================================
#
# The first version of this silently found nothing and posted `no writable disk >= 16 GiB`, which says
# the selection failed but not WHY. Every rejection now carries its reason to the share, so a failed
# run names the disk and the property that excluded it instead of being a dead end.
pick_disk() {
    best=""
    best_size=0
    for dev in $(diskutil list physical 2>/dev/null | sed -nE 's#^/dev/(disk[0-9]+).*#\1#p'); do
        info=$(diskutil info "/dev/$dev" 2>/dev/null) || { say "disk $dev: no info"; continue; }
        size=$(printf '%s\n' "$info" | sed -nE 's/^[[:space:]]*Disk Size:.*\(([0-9]+) Bytes\).*/\1/p' | head -n1)
        case "$size" in ''|*[!0-9]*) say "disk $dev: no parsable size"; continue ;; esac
        if printf '%s\n' "$info" | grep -Eq '^[[:space:]]*(Read-Only (Media|Device)|(Media|Device) Read-Only):[[:space:]]*Yes'; then
            say "disk $dev: read-only ($size bytes) - skipped"
            continue
        fi
        if [ "$size" -lt "$MIN_BYTES" ]; then
            say "disk $dev: too small ($size bytes) - skipped"
            continue
        fi
        say "candidate /dev/$dev ($size bytes)"
        if [ "$size" -gt "$best_size" ]; then best="$dev"; best_size="$size"; fi
    done
    [ -n "$best" ] && printf '/dev/%s\n' "$best"
}

say "waiting for a target disk"
n=0
DISK=""
while :; do
    # = diskutil IS NOT USABLE FOR THE FIRST SECONDS OF RECOVERY, AND THIS WAITS FOR IT =====
    #
    # MEASURED on this leg's own boot: run from `rc.cdrom.sh`, `diskutil list physical` answers
    #
    #     Unable to run because unable to use the DiskManagement framework. ...
    #     DiskArbitration framework being unavailable
    #
    # because `rc.cdrom.sh` runs BEFORE the launchd jobs that start DiskArbitration. dockur never hit
    # this because its bootstrap is a virtio-9p MOUNT that blocks until the 9p service is up - by
    # which time DiskArbitration is too. This bootstrap is a forked fetch, so it arrives EARLY.
    #
    # So the wait is on `diskutil list` producing something other than that error. It is the same
    # job the 9p mount was doing implicitly: do not touch the disk layer until the disk layer exists.
    probe=$(diskutil list physical 2>&1)
    case "$probe" in
        *"DiskManagement framework"*|*"DiskArbitration"*|"")
            # KEEP WAITING, DO NOT FAIL: this is not an error, it is "the disk layer is not up yet".
            # MEASURED on the 9p boot: DiskArbitration took more than five minutes to appear; a
            # `fail` here just aborted and let launchd re-run the job, which then succeeded - so the
            # wait is raised and it never fails mid-boot.
            n=$((n + 1))
            [ "$n" -ge 600 ] && { say "$probe"; fail "DiskArbitration never became available"; }
            sleep 2
            continue ;;
    esac
    DISK=$(pick_disk) && break
    n=$((n + 1))
    if [ "$n" -ge 60 ]; then
        say "--- diskutil list physical ---"
        say "$probe"
        fail "no writable disk >= 16 GiB"
    fi
    sleep 2
done
say "target is $DISK"

# = 3 - ERASE IT =======================================================================
say "erasing $DISK as APFS \"$TARGET_NAME\""
diskutil eraseDisk APFS "$TARGET_NAME" GPT "$DISK" || fail "eraseDisk failed"

n=0
until [ -d "$TARGET_VOL" ]; do
    n=$((n + 1))
    [ "$n" -ge 60 ] && fail "the target volume never mounted"
    sleep 1
done
say "target volume is mounted at $TARGET_VOL"

# = 4/5 - PREPARE THE FIRST-BOOT PAYLOAD, THEN LET startosinstall RUN =====================
#
# THE PAYLOAD IS BUILT BEFORE THE INSTALL STARTS, not during it: once startosinstall is running this
# shell must be ready to react to SIGUSR1 within seconds, and nothing slow may sit between catching it
# and writing the files.

prepare_first_boot() {
    # = INSTALL THE TWO PACKAGES, DO NOT WRITE LOOSE FILES ==============================
    #
    # MEASURED: `cp`/`touch` into "$TARGET_VOL/private/var/..." at this moment does NOT survive to
    # first boot - the disk reaches the Setup Assistant with no admin and no agent, because
    # `/private/var` is a firmlink into the APFS Data volume and a raw write lands on the wrong side
    # of the volume group. `installer -pkg -target "$TARGET_VOL"` knows the group and writes into the
    # Data volume, so the files survive. That is exactly what dockur/macos does, and it is why its
    # install reaches a desktop.
    #
    # `skipsetup.pkg` lays `.AppleSetupDone` + `.skipbuddy` and generates the Setup Assistant pref;
    # `admin.pkg` creates the admin account (admin/admin) and sets autologin. Both are dockur/macos's
    # own MIT-licensed, prebuilt flat packages, staged verbatim on the 9p share.
    if [ ! -f "$SHARE/skipsetup.pkg" ] || [ ! -f "$SHARE/admin.pkg" ]; then
        report "STAGE-FAIL packages missing"
        return 1
    fi
    # = ONLY skipsetup.pkg HERE. admin.pkg IS A FIRST-BOOT JOB, NOT AN INSTALL-TIME ONE ======
    #
    # MEASURED: installing admin.pkg at this SIGUSR1 moment failed with
    #     [admin] ERROR: local user database is missing
    # because `/private/var/db/dslocal/nodes/Default/users` does not exist yet - macOS creates the
    # local directory-service database DURING first boot, not while startosinstall prepares. dockur
    # does exactly this split: skipsetup.pkg at prepare time (it only lays marker files), and
    # admin.pkg at FIRST BOOT (its firstboot/launch.sh waits for the user db, then `installer -pkg`
    # admin). So admin.pkg is staged as a FILE for the first-boot daemon, not run here.
    # = TRY THE DATA VOLUME FIRST: mount it and write the payload where the booted system reads it ==
    #
    # The booted system's /private/var and /Library live on "Macintosh HD - Data". At SIGUSR1 the
    # volume GROUP may exist but the Data volume is not auto-mounted. Mount it and write there; if it
    # is not there yet, fall through to the --installpackage path.
    for cand in "/Volumes/Macintosh HD - Data" "$TARGET_VOL"; do
        diskutil mount "$cand" >/dev/null 2>&1 || :
    done
    DV=""
    for cand in "/Volumes/Macintosh HD - Data" "/Volumes/Macintosh HD"; do
        [ -d "$cand/private/var" ] && { DV="$cand"; break; }
    done
    # WAIT for the Data volume: MEASURED DV-NONE right at SIGUSR1, but startosinstall creates the
    # volume group as prepare completes and holds a --rebootdelay, so the Data volume appears within
    # seconds. Poll for it (up to ~2 min), mount, and write the payload THERE.
    i=0
    while [ "$i" -lt 60 ]; do
        for cand in "/Volumes/Macintosh HD - Data"; do
            diskutil mount "$cand" >/dev/null 2>&1 || :
        done
        DV=""
        for cand in "/Volumes/Macintosh HD - Data"; do
            [ -d "$cand/private/var" ] && { DV="$cand"; break; }
        done
        [ -n "$DV" ] && break
        i=$((i + 1))
        sleep 2
    done
    if [ -n "$DV" ]; then
        report "DV-FOUND $DV (after ${i}x2s)"
        mkdir -p "$DV/private/var/db" "$DV/Library/LaunchDaemons" "$DV/Library/Application Support/easyvm" 2>/dev/null
        : > "$DV/private/var/db/.AppleSetupDone" && chmod 0644 "$DV/private/var/db/.AppleSetupDone" 2>/dev/null && report "DV-MARKER-OK" || report "DV-MARKER-FAIL"
        cp "$SHARE/m14-firstboot.sh" "$DV/Library/Application Support/easyvm/firstboot.sh" 2>/dev/null && report "DV-FIRSTBOOT-OK" || report "DV-FIRSTBOOT-FAIL"
        cp "$SHARE/org.easyvm.firstboot.plist" "$DV/Library/LaunchDaemons/org.easyvm.firstboot.plist" 2>/dev/null || :
        cp "$SHARE/admin.pkg" "$DV/Library/Application Support/easyvm/admin.pkg" 2>/dev/null || :
        cp "$SHARE/easyvm-agent-macos-amd64" "$DV/Library/Application Support/easyvm/easyvm-agent-macos-amd64" 2>/dev/null || :
        chmod 0755 "$DV/Library/Application Support/easyvm/firstboot.sh" "$DV/Library/Application Support/easyvm/easyvm-agent-macos-amd64" 2>/dev/null || :
        chmod 0644 "$DV/Library/LaunchDaemons/org.easyvm.firstboot.plist" "$DV/Library/Application Support/easyvm/admin.pkg" 2>/dev/null || :
        chown -R 0:0 "$DV/Library/LaunchDaemons/org.easyvm.firstboot.plist" "$DV/Library/Application Support/easyvm" 2>/dev/null || :
    else
        report "DV-NONE (vols: $(ls /Volumes 2>/dev/null | tr '\n' ' '))"
    fi

    # skipsetup.pkg is passed to startosinstall with --installpackage (see below), NOT installed here:
    # MEASURED, `installer -pkg` at this SIGUSR1 moment wrote .AppleSetupDone to /Volumes/Macintosh HD
    # and it WAS visible then (MARKER-VISIBLE), yet the booted system still showed Setup Assistant -
    # startosinstall builds/replaces the boot volume after this window, so a USR1 write is discarded.
    # `--installpackage` makes it part of the install transaction, into the final volume.

    # THE FIRST-BOOT LAUNCHDAEMON + admin.pkg, staged as files. The daemon runs at the real first
    # boot: it installs admin.pkg (now that dslocal exists) and then our agent.
    daemons="$TARGET_VOL/Library/LaunchDaemons"
    support="$TARGET_VOL/Library/Application Support/easyvm"
    mkdir -p "$daemons" "$support" || { report "STAGE-FAIL mkdir daemons"; return 1; }
    cp "$SHARE/m14-firstboot.sh" "$support/firstboot.sh" || { report "STAGE-FAIL fetch firstboot.sh"; return 1; }
    cp "$SHARE/org.easyvm.firstboot.plist" "$daemons/org.easyvm.firstboot.plist" || { report "STAGE-FAIL fetch firstboot.plist"; return 1; }
    cp "$SHARE/admin.pkg" "$support/admin.pkg" || { report "STAGE-FAIL fetch admin.pkg"; return 1; }
    # THE AGENT BINARY, staged INTO THE TARGET so first boot is self-contained (the HTTP share is
    # per-run and gone once this run ends; firstboot must not depend on it still existing).
    cp "$SHARE/easyvm-agent-macos-amd64" "$support/easyvm-agent-macos-amd64" || { report "STAGE-FAIL fetch agent"; return 1; }
    chown 0:0 "$support/firstboot.sh" "$daemons/org.easyvm.firstboot.plist" "$support/admin.pkg" "$support/easyvm-agent-macos-amd64" || { report "STAGE-FAIL chown firstboot"; return 1; }
    chmod 755 "$support/firstboot.sh" "$support/easyvm-agent-macos-amd64" || { report "STAGE-FAIL chmod firstboot.sh"; return 1; }
    chmod 644 "$daemons/org.easyvm.firstboot.plist" || { report "STAGE-FAIL chmod firstboot.plist"; return 1; }
    chmod 644 "$support/admin.pkg" || { report "STAGE-FAIL chmod admin.pkg"; return 1; }

    : > "$TARGET_VOL/private/var/db/.easyvm-firstboot-staged" 2>/dev/null || :
    return 0
}

# SIGUSR1 FROM startosinstall MEANS "PREPARE DONE, TARGET STILL MOUNTED" ================
#
# The trap writes the payload and signals the installer to drop its reboot delay. If writing fails it
# signals anyway but records the failure, so the host sees a failed install rather than a boot that
# silently lacks an account.
trap 'say "startosinstall signalled: preparing done"; if prepare_first_boot; then say "first-boot payload staged"; report "STAGED"; kill -USR1 "$INSTALL_PID" 2>/dev/null || :; else say "FAILED to stage first-boot payload"; report "FAILED staging"; kill -USR1 "$INSTALL_PID" 2>/dev/null || :; fi' USR1

say "starting startosinstall on $TARGET_VOL"
report "INSTALLING"
"$S" --volume "$TARGET_VOL" --agreetolicense \
     --installpackage "$SHARE/skipsetup.pkg" \
     --installpackage "$SHARE/easyvm-firstboot.pkg" \
     --rebootdelay 300 --pidtosignal $$ &
INSTALL_PID=$!

wait "$INSTALL_PID"
rc=$?
# = `wait` RETURNS 138 WHEN THE USR1 TRAP INTERRUPTS IT, AND THAT IS NOT A FAILURE =====
#
# MEASURED while testing this script: `wait` in a shell that has a USR1 trap returns 128+10=138 the
# moment the trap runs - even though the child is still alive and will exit 0. Taken at face value
# that reads as "startosinstall exited 138" and fails an install that is WORKING. So the exit code is
# only trusted once the child is really gone; while it is still alive the wait is retried, and the
# retry that finally reaps it carries the true status.
while kill -0 "$INSTALL_PID" 2>/dev/null; do
    wait "$INSTALL_PID"
    rc=$?
done
say "startosinstall exited $rc"
if [ "$rc" -ne 0 ]; then
    # KEEP APPLE'S OWN ERROR, which is the only text that says WHY startosinstall failed (exit 13 is
    # "the installer aborted"; the reason is in /var/log/install.log). Copy it to the share before we
    # fail, so a failure is diagnosable from the host instead of just "exited 13".
    [ -f /var/log/install.log ] && tail -c 20000 /var/log/install.log > "$SHARE/apple-install.log" 2>/dev/null || :
    report "FAILED startosinstall exited $rc"
    fail "startosinstall exited $rc"
fi

# = STARTOSINSTALL FINISHED: NOW THE DATA VOLUME EXISTS. WRITE THE PAYLOAD THERE. =========
#
# MEASURED: everything written to "/Volumes/Macintosh HD" during the USR1 prepare phase is DISCARDED -
# that path is the pre-grouop System volume startosinstall rebuilds. The BOOTED system's /private/var
# and /Library firmlink to the DATA volume, which only exists AFTER startosinstall prepares. So the
# Setup Assistant markers and the firstboot LaunchDaemon must be written NOW, into
# "Macintosh HD - Data", in the reboot window (--rebootdelay 300 gives 5 minutes).
report "POSTWAIT-VOLS: $(ls /Volumes 2>/dev/null | tr '\n' ' ')"
diskutil mount "/Volumes/Macintosh HD - Data" >/dev/null 2>&1 || :
DATA_VOL=""
for cand in "/Volumes/Macintosh HD - Data" "/Volumes/Macintosh HD"; do
    [ -d "$cand/private/var" ] && { DATA_VOL="$cand"; break; }
done
report "POSTWAIT-DATA: ${DATA_VOL:-NONE}"
if [ -n "$DATA_VOL" ]; then
    say "writing first-boot payload into $DATA_VOL"
    if mkdir -p "$DATA_VOL/private/var/db" "$DATA_VOL/Library/LaunchDaemons" "$DATA_VOL/Library/Application Support/easyvm" 2>>"$LOG"; then
        : > "$DATA_VOL/private/var/db/.AppleSetupDone" && chmod 0644 "$DATA_VOL/private/var/db/.AppleSetupDone" || report "DATAFAIL setupdone"
        cp "$SHARE/m14-firstboot.sh" "$DATA_VOL/Library/Application Support/easyvm/firstboot.sh" || report "DATAFAIL cp firstboot"
        cp "$SHARE/org.easyvm.firstboot.plist" "$DATA_VOL/Library/LaunchDaemons/org.easyvm.firstboot.plist" || report "DATAFAIL cp plist"
        cp "$SHARE/admin.pkg" "$DATA_VOL/Library/Application Support/easyvm/admin.pkg" || report "DATAFAIL cp admin"
        cp "$SHARE/easyvm-agent-macos-amd64" "$DATA_VOL/Library/Application Support/easyvm/easyvm-agent-macos-amd64" || report "DATAFAIL cp agent"
        chmod 0755 "$DATA_VOL/Library/Application Support/easyvm/firstboot.sh" "$DATA_VOL/Library/Application Support/easyvm/easyvm-agent-macos-amd64" 2>/dev/null || :
        chmod 0644 "$DATA_VOL/Library/LaunchDaemons/org.easyvm.firstboot.plist" "$DATA_VOL/Library/Application Support/easyvm/admin.pkg" 2>/dev/null || :
        chown -R 0:0 "$DATA_VOL/Library/LaunchDaemons/org.easyvm.firstboot.plist" "$DATA_VOL/Library/Application Support/easyvm" "$DATA_VOL/private/var/db/.AppleSetupDone" 2>/dev/null || :
        [ -e "$DATA_VOL/private/var/db/.AppleSetupDone" ] && report "DATAVOL-DONE $DATA_VOL" || report "DATAVOL-MARKER-MISSING"
    else
        report "DATAFAIL mkdir $DATA_VOL"
    fi
else
    report "DATAFAIL no data volume found (vols: $(ls /Volumes 2>/dev/null | tr '\n' ' '))"
fi

report "PREPARED"
say "prepared; waiting for reboot"
while :; do sleep 60; done

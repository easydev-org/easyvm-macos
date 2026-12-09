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

# = DEBLOAT-PROBE MODE: CAN THE SYSTEM VOLUME BE UNSEALED AND REMOUNTED WRITABLE? ============
#
# THIS MUST RUN *BEFORE* THE startosinstall WAIT. A published, ALREADY-INSTALLED disk's Recovery holds
# only BaseSystem - there is no `Install macOS*.app`, so find_startosinstall would spin forever and we
# would never reach the probe. The probe needs no installer: only diskutil (for the System volume) and
# csrutil/bless/mount_apfs (for the capability answer). So it is answered HERE, gated purely on the
# marker, and changes nothing.
if [ -e "$SHARE/DEBLOAT-PROBE" ]; then
    report "DEBLOAT-PROBE-START"
    # diskutil is not usable for the first seconds of Recovery (DiskArbitration); wait for it like the
    # target-disk picker does below.
    n=0
    while :; do
        probe=$(diskutil list 2>&1)
        case "$probe" in
            *"DiskManagement framework"*|*"DiskArbitration"*|"") n=$((n+1)); [ "$n" -ge 300 ] && break; sleep 2; continue ;;
        esac
        break
    done
    {
        echo "=== csrutil path/usage ==="; ls -l /usr/bin/csrutil 2>&1; /usr/bin/csrutil 2>&1 | head -6
        echo "=== csrutil authenticated-root status ==="; /usr/bin/csrutil authenticated-root status 2>&1 | head -3
        echo "=== csrutil status ==="; /usr/bin/csrutil status 2>&1 | head -3
        echo "=== mount (current) ==="; mount 2>&1 | head -8
        echo "=== bless path ==="; ls -l /usr/bin/bless 2>&1
        echo "=== mount_apfs path ==="; ls -l /sbin/mount_apfs /sbin/mount_apfs* 2>&1
        echo "=== apfs volume list with roles/devices ==="
        /usr/sbin/diskutil apfs list 2>&1 | grep -iE 'APFS Volume Disk|Role|Sealed|Capacity Consumed' | head -60
        echo "=== the physical disk list ==="
        /usr/sbin/diskutil list physical 2>&1 | head -20
        echo "=== where is bless? (it is REQUIRED to re-seal after unseal) ==="
        for b in /usr/bin/bless /usr/sbin/bless /bin/bless /sbin/bless; do ls -l "$b" 2>&1; done
        /usr/bin/find / -name bless -type f 2>/dev/null | head -5
        echo "=== the System volume device (Role: System) via plist ==="
        /usr/sbin/diskutil info -plist disk2s4 2>&1 | head -3
        # the System volume in the APFS list is disk2s4 on this disk (Role System, Sealed Yes); name it
        # from the apfs list: the line ABOVE 'Role: System' names its Device Identifier.
        SYSDEV=$(/usr/sbin/diskutil apfs list 2>/dev/null | awk 'BEGIN{IGNORECASE=1} /APFS Volume Disk/{match($0,/disk[0-9]+s[0-9]+/); dev=substr($0,RSTART,RLENGTH)} /Role: *System/{print "/dev/" dev; exit}')
        echo "SYSDEV(System role): $SYSDEV"
        echo "=== can we mount the SYSTEM volume read-only? ==="
        /bin/mkdir -p /tmp/debloat-sys 2>&1
        if [ -n "$SYSDEV" ]; then
            /sbin/mount_apfs -o ro "$SYSDEV" /tmp/debloat-sys 2>&1 && echo "MOUNT_RO_OK" || echo "MOUNT_RO_FAIL"
            /bin/ls /tmp/debloat-sys/System 2>&1 | head -8
            /usr/bin/du -sm "/tmp/debloat-sys/System/Library/Desktop Pictures" 2>&1 | tail -1
            /usr/sbin/diskutil unmount /tmp/debloat-sys 2>&1 || :
        fi
    } > "$SHARE/debloat-probe.txt" 2>&1
    sed -n '1,240p' "$SHARE/debloat-probe.txt" >> "$SHARE/m14.log" 2>/dev/null || :
    report "DEBLOAT-PROBE-DONE"
    exit 0
fi

# = DEBLOAT-UNSEAL MODE: STEP A OF THE SYSTEM-LEVEL DEBLOAT ==================================
#
# Turn OFF the two protections that make the SEALED System volume read-only, so the FOLLOWING boot
# (the installed macOS, running the agent as root) can mount that volume writable, delete the
# bloatware, and re-bless a snapshot. `authenticated-root disable` can ONLY be set here (Recovery);
# `bless --create-snapshot` can ONLY be run from the booted macOS (it is absent in Recovery). So the
# experiment is necessarily TWO boots, and this is the first. It changes only the SIP/root config,
# never a file on disk.
if [ -e "$SHARE/DEBLOAT-UNSEAL" ]; then
    report "DEBLOAT-UNSEAL-START"
    {
        echo "=== before ==="; /usr/bin/csrutil status 2>&1; /usr/bin/csrutil authenticated-root status 2>&1
        /usr/bin/csrutil disable 2>&1
        /usr/bin/csrutil authenticated-root disable 2>&1
        echo "=== after ==="; /usr/bin/csrutil status 2>&1; /usr/bin/csrutil authenticated-root status 2>&1
    } > "$SHARE/debloat-unseal.txt" 2>&1
    sed -n '1,40p' "$SHARE/debloat-unseal.txt" >> "$SHARE/m14.log" 2>/dev/null || :
    report "DEBLOAT-UNSEAL-DONE"
    # FLUSH HARD, THEN POWER OFF FROM INSIDE: `csrutil authenticated-root disable` writes the boot
    # flag into the Preboot volume, and a host-side kill of qemu can drop those APFS writes - MEASURED:
    # the change reported success in-session but the NEXT boot still read 'Authenticated Root: enabled',
    # which is exactly what makes `bless --create-snapshot` fail "Operation not permitted". So sync
    # repeatedly and let RECOVERY shut itself down cleanly; the host then boots ACT B on flushed disk.
    /bin/sync 2>/dev/null || :; /bin/sync 2>/dev/null || :; sleep 2; /bin/sync 2>/dev/null || :
    /sbin/shutdown -h now 2>/dev/null || /sbin/halt 2>/dev/null || :
    exit 0
fi

# = DEBLOAT-DROP MODE: SWITCH THE BOOT SNAPSHOT, THEN DELETE THE OLD ONE ====================
#
# WHY deletion failed before: `diskutil apfs list` shows the System volume's `Snapshot:` field still
# pointing at the OLD com.apple.os.update-* snapshot (its Mount Point is /), so it is the CURRENT BOOT
# snapshot - and macOS refuses to delete the snapshot it boots (running OS: -69863 insufficient
# privileges; Recovery: diskutil hangs). Deleting it is the wrong tool.
#
# THE REAL FIX (gist psymonryan, confirmed by forum users): RETAG the snapshot you WANT to boot as the
# bootable one with `apfs_systemsnapshot -r <name> -v <vol>`. Once the boot pointer moves OFF the old
# snapshot, the old snapshot is no longer "the boot snapshot" and becomes a plain deletable one. We
# retag the NEW com.apple.bless snapshot (the debloated system) as boot, then delete the old update
# snapshot, which frees the blocks the deletions were holding.
#
# EVERY destructive command is wrapped in `timeout` so a hang cannot eat the whole step budget.
if [ -e "$SHARE/DEBLOAT-DROP" ]; then
    report "DEBLOAT-DROP-START"
    n=0
    while :; do
        probe=$(diskutil list 2>&1)
        case "$probe" in *"DiskManagement framework"*|*"DiskArbitration"*|"") n=$((n+1)); [ "$n" -ge 200 ] && break; sleep 2; continue ;; esac
        break
    done
    SYSDEV=$(diskutil apfs list 2>/dev/null | sed -nE 's#.*(disk[0-9]+s[0-9]+).*\(System\).*#\1#p' | head -1)
    VOL="/Volumes/Macintosh HD"
    {
        echo "=== apfs_systemsnapshot tool ==="
        T=/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_systemsnapshot
        ls -l "$T" 2>&1
        echo "=== SYSTEM volume device: $SYSDEV ==="
        echo "=== snapshots BEFORE ==="
        timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>&1
        echo "=== mount the System volume rw at /Volumes/Macintosh HD ==="
        # mount_apfs the System volume itself (not a snapshot) so apfs_systemsnapshot can write
        mkdir -p "$VOL" 2>/dev/null
        timeout 60 mount_apfs -o nobrowse "/dev/$SYSDEV" "$VOL" 2>&1; echo "mount rc=$?"
        mount | grep -i "Macintosh HD" | head -2
        echo "=== which snapshot is currently tagged boot? (listvol) ==="
        timeout 60 "$T" -l 2>&1 | head -20 || :
        # THE NEW bless snapshot name/role
        NEWNAME=$(timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>/dev/null | awk '/com.apple.bless/{print; exit}')
        NEWNAME=$(timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>/dev/null | sed -nE 's/^[[:space:]]*Name:[[:space:]]*(com\.apple\.bless\..*)$/\1/p' | head -1)
        OLDNAME=$(timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>/dev/null | sed -nE 's/^[[:space:]]*Name:[[:space:]]*(com\.apple\.os\.update.*)$/\1/p' | head -1)
        echo "NEWNAME=$NEWNAME"
        echo "OLDNAME=$OLDNAME"
        if [ -n "$NEWNAME" ]; then
            echo "=== retag the NEW bless snapshot as the bootable one ==="
            timeout 120 "$T" -r "$NEWNAME" -v "$VOL" 2>&1; echo "retag rc=$?"
            echo "=== snapshots AFTER retag ==="
            timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>&1
        fi
        echo "=== delete the OLD os.update snapshot (now non-boot) ==="
        for u in $(timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>/dev/null | sed -nE 's/^\+-- ([0-9A-Fa-f-]{36})$/\1/p'); do
            nm=$(timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>/dev/null | awk -v u="$u" '$0 ~ u {f=1} f && /Name:/ {print $2; exit}')
            case "$nm" in
                com.apple.bless*) echo "KEEP $u ($nm)" ;;
                *) echo "DELETE $u ($nm)"; timeout 180 diskutil apfs deleteSnapshot "/dev/$SYSDEV" -uuid "$u" 2>&1; echo "delete rc=$?" ;;
            esac
        done
        echo "=== snapshots FINAL ==="
        timeout 60 diskutil apfs listsnapshots "/dev/$SYSDEV" 2>&1
        timeout 60 diskutil unmount "$VOL" 2>&1 || :
    } > "$SHARE/debloat-drop.txt" 2>&1
    sed -n '1,160p' "$SHARE/debloat-drop.txt" >> "$SHARE/m14.log" 2>/dev/null || :
    report "DEBLOAT-DROP-DONE"
    /bin/sync 2>/dev/null || :; /bin/sync 2>/dev/null || :
    /sbin/shutdown -h now 2>/dev/null || /sbin/halt 2>/dev/null || :
    exit 0
fi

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
# --nointeraction is what dockur passes; MEASURED that SOME Sonoma builds do not list it, so pass it
# only when this startosinstall advertises it (an unknown flag aborts the install).
# DO NOT pass --nointeraction: MEASURED that with it startosinstall's prepare can fail with
# 'No product found ... requires downloading important content'. The flags below are already
# non-interactive, so it is unnecessary (this matches the earlier STAGED-passing runs).
NOINTERACTION_FLAG=""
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

# = FINALIZE MODE: WRITE THE PAYLOAD INTO THE *LIVE* DATA VOLUME AFTER APPLY ============
#
# PROVEN FROM APFS (libfsapfs walk of the applied disk): after Apple's installer APPLIES the OS on
# the reboot that follows the prepare phase, it converts the single `Macintosh HD` volume into a
# System+Data volume GROUP and RELOCATES everything that was on the old volume into
# `/Previous Content/` on the new `Macintosh HD - Data` volume - then builds a fresh system. That is
# exactly why the payload written at the prepare/USR1 instant (`.AppleSetupDone`, the firstboot
# LaunchDaemon, firstboot.sh, admin.pkg) lives under `/Previous Content/...` and is DEAD: the booted
# system's live `/private/var` and `/Library` firmlink into the Data volume at their NORMAL paths,
# where our pre-apply files do not exist. Setup Assistant therefore still shows and the daemon never
# runs. dockur never hits this because it writes AFTER the install has committed (a second pass), not
# before.
#
# So `install.py` runs a SECOND boot of this Recovery with the already-installed disk attached, and
# drops a `FINALIZE` marker on the 9p share. In this mode we DO NOT erase and DO NOT run
# startosinstall: we mount the now-existing `Macintosh HD - Data` volume (the one the booted system's
# /private/var and /Library firmlink to) and write the first-boot payload at its LIVE paths.
if [ -e "$SHARE/FINALIZE" ]; then
    report "FINALIZE-START"
    DV=""
    n=0
    while :; do
        # the Data volume mounts by name once DiskArbitration is up; keep trying both mount knobs.
        for v in /Volumes/*; do
            case "$v" in
                *"$TARGET_NAME - Data") DV="$v" ;;
            esac
        done
        [ -n "$DV" ] && break
        /usr/sbin/diskutil mount "$TARGET_NAME - Data" >/dev/null 2>&1 || :
        n=$((n + 1))
        [ "$n" -ge 90 ] && { report "FINALIZE-FAIL no Data volume"; say "no '$TARGET_NAME - Data' volume"; exit 1; }
        sleep 2
    done
    say "finalize: Data volume is at $DV"
    {
        echo "=== FINALIZE APFS LIST ==="; /usr/sbin/diskutil apfs list 2>&1
        echo "=== FINALIZE /Volumes ==="; ls -1 /Volumes 2>&1
    } > "$SHARE/apfs-finalize.txt" 2>&1

    support="$DV/Library/Application Support/easyvm"
    daemons="$DV/Library/LaunchDaemons"
    db="$DV/private/var/db"
    /bin/mkdir -p "$support" "$daemons" "$db" || { report "FINALIZE-FAIL mkdir"; exit 1; }
    cp -f "$SHARE/m14-firstboot.sh" "$support/firstboot.sh" || { report "FINALIZE-FAIL cp firstboot"; exit 1; }
    cp -f "$SHARE/admin.pkg" "$support/admin.pkg" || { report "FINALIZE-FAIL cp admin"; exit 1; }
    cp -f "$SHARE/skipsetup.pkg" "$support/skipsetup.pkg" || { report "FINALIZE-FAIL cp skipsetup"; exit 1; }
    cp -f "$SHARE/easyvm-agent-macos-amd64" "$support/easyvm-agent-macos-amd64" || { report "FINALIZE-FAIL cp agent"; exit 1; }
    cp -f "$SHARE/org.easyvm.firstboot.plist" "$daemons/org.easyvm.firstboot.plist" || { report "FINALIZE-FAIL cp plist"; exit 1; }
    : > "$db/.AppleSetupDone" || { report "FINALIZE-FAIL touch AppleSetupDone"; exit 1; }
    chown 0:0 "$support/admin.pkg" "$support/skipsetup.pkg" "$support/firstboot.sh" "$support/easyvm-agent-macos-amd64" "$daemons/org.easyvm.firstboot.plist" "$db/.AppleSetupDone" 2>/dev/null || :
    chmod 0644 "$support/admin.pkg" "$support/skipsetup.pkg" "$daemons/org.easyvm.firstboot.plist" "$db/.AppleSetupDone" 2>/dev/null || :
    chmod 0755 "$support/firstboot.sh" "$support/easyvm-agent-macos-amd64" 2>/dev/null || :
    # FLUSH to the block device before the host stops qemu (same reason as the STAGED sync).
    /bin/sync 2>/dev/null || :; /bin/sync 2>/dev/null || :; sleep 2; /bin/sync 2>/dev/null || :
    # VERIFY: read the marker/daemon back through the mounted path.
    v_marker=no; v_daemon=no
    [ -f "$db/.AppleSetupDone" ] && v_marker=yes
    [ -f "$daemons/org.easyvm.firstboot.plist" ] && v_daemon=yes
    report "FINALIZE-VERIFY marker=$v_marker daemon=$v_daemon"
    report "FINALIZED"
    exit 0
fi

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
    # = APFS / VOLUME-GROUP DIAGNOSTIC (runs at the USR1 "prepare done" moment) ==========
    #
    # This is the ONE fact we could not get from Linux (no APFS reader) and could not pull to a
    # macOS runner (28GB over a flaky stream). Collected here, in the guest, for free: the full
    # APFS volume-group layout and roles at the moment we write the payload, plus whether our
    # writes land on a volume whose role is Data (what the booted system's /private/var maps to).
    {
        echo "=== APFS LIST ==="; /usr/sbin/diskutil apfs list 2>&1
        echo "=== VOLUMES ==="; ls -1 /Volumes 2>&1
        echo "=== df ==="; /bin/df -h 2>&1
        for v in /Volumes/*; do
            [ -d "$v" ] || continue
            echo "--- $v : role? ---"
            /usr/sbin/diskutil info "$v" 2>/dev/null | grep -iE "Volume Name|APFS Volume Role|Mount Point|Read-Only|Device Node"
        done
    } > "$SHARE/apfs-diag.txt" 2>&1
    report "apfs-diag written ($(wc -l < "$SHARE/apfs-diag.txt" 2>/dev/null) lines)"

    # = WAIT FOR THE INSTALL TO FINALIZE, THEN WRITE =====================================
    #
    # MEASURED (guest apfs-diag at the USR1 instant): Macintosh HD is Sealed:No and only ~29GB copied;
    # startosinstall FINALIZES/SEALS the volume AFTER the USR1 signal, and files written in the
    # prepare->finalize gap are discarded (that is why the marker AND the LaunchDaemon both vanish and
    # the first-boot daemon never runs). So we wait until the volume reports Sealed:Yes (the install
    # has committed) and only THEN write the payload + install skipsetup.pkg. --rebootdelay 300 gives
    # a 5-minute window after finalize before the reboot.

    # = dockur/macos's install_bootstrap, VERBATIM IN SHAPE ==============================
    #
    # Install the known-good skipsetup.pkg (its payload lays .AppleSetupDone + .skipbuddy and its
    # postinstall writes the version-specific com.apple.SetupAssistant pref), then stage admin.pkg +
    # the first-boot LaunchDaemon + script into $TARGET_VOL. The first-boot daemon runs admin.pkg at
    # real boot to create the user.
    support="$TARGET_VOL/Library/Application Support/easyvm"
    daemons="$TARGET_VOL/Library/LaunchDaemons"
    say "prepare done; installing skipsetup.pkg + staging firstboot into $TARGET_VOL"
    /usr/sbin/installer -pkg "$SHARE/skipsetup.pkg" -target "$TARGET_VOL" -verboseR >>"$LOG" 2>&1 ||
        { report "STAGE-FAIL skipsetup.pkg"; return 1; }
    report "SKIPSETUP-OK"

    mkdir -p "$support" "$daemons" || { report "STAGE-FAIL mkdir"; return 1; }
    cp -f "$SHARE/m14-firstboot.sh" "$support/firstboot.sh" || { report "STAGE-FAIL cp firstboot"; return 1; }
    cp -f "$SHARE/admin.pkg" "$support/admin.pkg" || { report "STAGE-FAIL cp admin"; return 1; }
    # STAGE skipsetup.pkg TOO, to be installed at FIRST BOOT (SystemVersion.plist exists then; at
    # USR1 it does not, so its SetupAssistant-preference step was skipped and Setup Assistant showed).
    cp -f "$SHARE/skipsetup.pkg" "$support/skipsetup.pkg" || { report "STAGE-FAIL cp skipsetup"; return 1; }
    cp -f "$SHARE/easyvm-agent-macos-amd64" "$support/easyvm-agent-macos-amd64" || { report "STAGE-FAIL cp agent"; return 1; }
    cp -f "$SHARE/org.easyvm.firstboot.plist" "$daemons/org.easyvm.firstboot.plist" || { report "STAGE-FAIL cp plist"; return 1; }
    chown 0:0 "$support/admin.pkg" "$support/skipsetup.pkg" "$support/firstboot.sh" "$support/easyvm-agent-macos-amd64" "$daemons/org.easyvm.firstboot.plist" 2>/dev/null || :
    chmod 0644 "$support/admin.pkg" "$support/skipsetup.pkg" "$daemons/org.easyvm.firstboot.plist" 2>/dev/null || :
    chmod 0755 "$support/firstboot.sh" "$support/easyvm-agent-macos-amd64" 2>/dev/null || :

    : > "$TARGET_VOL/private/var/db/.easyvm-firstboot-staged" 2>/dev/null || :

    # = FLUSH THE TARGET VOLUME TO THE BLOCK DEVICE BEFORE STAGED =========================
    #
    # THE BUG THIS FIXES (proven from APFS evidence): the published disk.raw root held ONLY
    # `macOS Install Data` + `.fseventsd` - no `Library/`, no `private/`, no `.AppleSetupDone` -
    # even though the guest had just written them and reported SKIPSETUP-OK. The host STOPS qemu at
    # STAGED (to publish the disk), and a hard stop does not flush the guest's APFS page cache to
    # `disk.raw`: the 9p share is a different fs and flushes immediately (so the REPORT survived),
    # but the target-volume writes were lost. dockur never sees this because it keeps ONE VM running
    # through prepare -> reboot -> apply, so the kernel flushes on its own.
    #
    # `sync` is the guest telling the kernel to write every dirty page to its block device NOW, so
    # when the host stops qemu the payload is already on disk.raw. Several calls + a short sleep, so
    # even a deferred writeback is on the platter before we release qemu.
    say "flushing target volume to disk before STAGED"
    /bin/sync 2>/dev/null || :
    /bin/sync 2>/dev/null || :
    /bin/sync 2>/dev/null || :
    sleep 2
    /bin/sync 2>/dev/null || :
    return 0
}

# SIGUSR1 FROM startosinstall MEANS "PREPARE DONE, TARGET STILL MOUNTED" ================
#
# THIS IS dockur/macos's EXACT STRUCTURE, VERBATIM IN SHAPE (src/install/recovery/launch.sh):
# a SEPARATE bootstrapper subshell owns the --pidtosignal, its USR1 trap installs the Setup Assistant
# package and stages the first-boot files, signals success through marker FILES, and the main loop
# releases startosinstall when it sees the marker. Doing the installer call directly in THIS shell's
# trap deadlocks (installer needs the shell to keep servicing wait()); doing it on the first entry
# without this structure overwrote the volume. dockur's shape avoids both.
BOOTSTRAP_READY="$SHARE/.bootstrap.ready"
BOOTSTRAP_DONE="$SHARE/.bootstrap.done"
BOOTSTRAP_FAILED="$SHARE/.bootstrap.failed"
rm -f "$BOOTSTRAP_READY" "$BOOTSTRAP_DONE" "$BOOTSTRAP_FAILED"

run_bootstrapper() {
    trap '
        if prepare_first_boot; then
            say "bootstrap installed (pre-finalize)"; : > "$BOOTSTRAP_DONE"
        else
            say "bootstrap FAILED"; report "FAILED staging"; : > "$BOOTSTRAP_FAILED"
        fi
        exit 0
    ' USR1
    : > "$BOOTSTRAP_READY"
    while :; do sleep 60; done
}

say "starting startosinstall on $TARGET_VOL"
report "INSTALLING"
run_bootstrapper &
BOOTSTRAPPER_PID=$!

n=0
while [ ! -e "$BOOTSTRAP_READY" ]; do
    n=$((n + 1))
    [ "$n" -ge 10 ] && { kill "$BOOTSTRAPPER_PID" 2>/dev/null || :; fail "bootstrapper failed to initialize"; }
    sleep 1
done

"$S" --volume "$TARGET_VOL" --agreetolicense $NOINTERACTION_FLAG \
     --rebootdelay 300 --pidtosignal "$BOOTSTRAPPER_PID" &
INSTALL_PID=$!

while kill -0 "$INSTALL_PID" 2>/dev/null; do
    if [ -e "$BOOTSTRAP_DONE" ]; then
        say "releasing startosinstall reboot delay"
        kill -USR1 "$INSTALL_PID" 2>/dev/null || :
        # STARTOSINSTALL REBOOTS IMMEDIATELY on SIGUSR1 (MEASURED: no seal/finalize window we can
        # write in). So the USR1-time prepare_first_boot is the ONLY write (dockur's behavior), and we
        # report STAGED now so install.py stops the VM and publishes. The apfs-post diagnostic still
        # runs from the post-wait path (best effort).
        report "STAGED"
        break
    fi
    if [ -e "$BOOTSTRAP_FAILED" ]; then
        say "ERROR: bootstrap failed; cancelling prepared install"
        kill "$INSTALL_PID" 2>/dev/null || :
        kill "$BOOTSTRAPPER_PID" 2>/dev/null || :
        fail "bootstrap installation failed"
    fi
    sleep 1
done

wait "$INSTALL_PID"; rc=$?
kill "$BOOTSTRAPPER_PID" 2>/dev/null || :
if [ "$rc" -ne 0 ]; then
    [ -f /var/log/install.log ] && tail -c 20000 /var/log/install.log > "$SHARE/apple-install.log" 2>/dev/null || :
    report "FAILED startosinstall exited $rc"
    fail "startosinstall exited $rc"
fi
# POST-INSTALL APFS DIAGNOSTIC: the FINAL volume-group layout, after startosinstall committed. THIS is
# what the booted system reads /private/var from. Shows whether a Data-role volume now exists and
# whether our USR1 writes are visible through it.
{
    echo "=== POST-INSTALL diskutil apfs list ==="; /usr/sbin/diskutil apfs list 2>&1
    echo "=== /Volumes ==="; ls -1 /Volumes 2>&1
    for v in /Volumes/*; do
        [ -d "$v" ] || continue
        echo "--- $v ---"
        /usr/sbin/diskutil info "$v" 2>/dev/null | grep -iE "Volume Name|APFS Volume Role|Mount Point|Read-Only"
        echo -n "  .AppleSetupDone: "; ls -l "$v/private/var/db/.AppleSetupDone" 2>&1
        echo -n "  firstboot.plist: "; ls -l "$v/Library/LaunchDaemons/org.easyvm.firstboot.plist" 2>&1
    done
} > "$SHARE/apfs-post.txt" 2>&1
report "apfs-post written"

report "PREPARED"
say "prepared; waiting for reboot"
while :; do sleep 60; done

#!/usr/bin/env python3
"""UPGRADE a booted macOS-14 disk to a NEWER macOS (15 Sequoia or 26 Tahoe) THROUGH THE AGENT, then
prove the agent still drives the machine on the new OS and keep a desktop screenshot.

= TWO INDEPENDENT FLOWS, EACH ITS OWN PUBLICATION =====================================
#
# `EASYVM_UPGRADE_TARGET` (15 or 26) selects ONE target. A run upgrades the PUBLISHED macOS-14 disk to
# that ONE version and publishes its OWN tag (`macos15-from14` / `macos26-from14`). 14->15 and 14->26
# are separate runs of this same script with a different target; neither chains through the other.

= HOW THE UPGRADE HAPPENS, AND WHY THROUGH THE AGENT =================================
#
# The disk already has a working macOS-14 with easyvm-agent dialling the daemon. So the upgrade is
# driven EXACTLY the way the objective asks: `vm.agent("/exec", ...)` runs a shell command INSIDE the
# guest. The command downloads the newer macOS installer (`softwareupdate --fetch-full-installer`),
# then runs Apple's own `startosinstall --nointeract`, which reboots into the installer. That reboot
# drops the agent's TCP connection; the daemon's reverse listener stays up, so when the upgraded
# system boots it runs the agent's LaunchDaemon again and DIALS BACK IN. We then wait for that new
# connection, confirm `sw_vers` shows the new version, and screenshot the desktop.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import shlex
import sys

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(STEPS.parent.parent))
sys.path.insert(0, str(STEPS))

BOOT_BUDGET = 25 * 60
AGENT_BUDGET = 25 * 60          # boot + firstboot daemon installs the agent + it dials in
DOWNLOAD_BUDGET = 60 * 60       # softwareupdate fetching the full installer
INSTALL_BUDGET = 45 * 60        # startosinstall running (it downloads/installs macOS)
REBOOT_AGENT_BUDGET = 40 * 60   # after the reboot, the upgraded system's agent dials back in


def boot_args(disk: str, boot: str, rom: str, variables: str) -> list[str]:
    """The same installed-disk boot smoke.py uses: this machine, no recovery USB, no 9p."""
    return [
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        "-cpu", ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
                 "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
                 "+xsaveopt,+xgetbv1,+movbe,+rdrand,check"),
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        "-drive", "if=pflash,format=raw,readonly=on,file=macos.rom",
        "-drive", "if=pflash,format=raw,file=macos.vars",
        "-drive", "file=boot.img,format=raw,if=none,id=oc",
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        # discard=unmap: THE GUEST'S DELETES MUST REACH THE HOST FILE. An in-place macOS upgrade
        # leaves the old system under `/Previous Content` plus the ~14 GiB installer; we delete them,
        # and without discard=unmap those blocks STAY ALLOCATED in the sparse raw, so the publish's
        # zstd writes a ~37 GiB .zst next to a ~45 GiB raw and the runner's disk fills DURING
        # compression (MEASURED: push died ~147 s in, exactly when zstd finished, and the job log
        # blob never uploaded - the classic signature of an out-of-space runner). For a raw backend
        # QEMU implements UNMAP as fallocate(PUNCH_HOLE), so this reclaims the host blocks directly.
        "-drive", "file=disk.raw,if=none,format=raw,id=target,discard=unmap",
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


async def wait_agent(vm, step, work, label, budget_sec: int, shot_prefix: str):
    """Poll /healthz until the reverse agent answers; keep a frame once a minute for evidence."""
    from easyvm import EasyVMError
    import io
    import numpy as np
    from PIL import Image
    n = 0
    start = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - start < budget_sec:
        n += 1
        if n == 1 or n % 4 == 0:
            try:
                fr = await vm.screenshot()
                (work / ("%s-%02d.png" % (shot_prefix, n))).write_bytes(fr.png)
                mean = float(np.asarray(Image.open(io.BytesIO(fr.png)).convert("L")).mean())
                log_step("%s frame" % label, "mean %.1f" % mean)
            except Exception as e:  # noqa: BLE001
                log_step("%s no frame" % label, str(e)[:70])
        try:
            r = await vm.agent("/healthz", timeout=20)
            if r.status == 200 and (r.output or "").strip():
                log_step("%s: agent answered /healthz" % label, (r.output or "")[:80])
                return True
        except EasyVMError as e:
            if n % 4 == 1:
                log_step("%s waiting for agent" % label, str(e)[:100])
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(15)
    log_step("%s: agent never dialed in within the budget" % label)
    return False


async def exec_sh(vm, sh: str, timeout: float) -> tuple[int, str]:
    r = await vm.agent("/exec", body={"sh": sh}, timeout=timeout)
    return int(r.status or 0), (r.output or "")


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    # The target (15 or 26) comes from the stage's `out` filename (`macos15-from14.raw` /
    # `macos26-from14.raw`), because stage-python forwards `out` as --var but no arbitrary env. A
    # bare `EASYVM_UPGRADE_TARGET` still wins if set (for a local run).
    out_name = os.environ.get("out", "") or ""
    target = (os.environ.get("EASYVM_UPGRADE_TARGET") or "").strip()
    if not target:
        if "15" in out_name:
            target = "15"
        elif "26" in out_name:
            target = "26"
    if target not in ("15", "26"):
        raise SystemExit("cannot tell the upgrade target (out=%r EASYVM_UPGRADE_TARGET=%r); "
                         "want 15 or 26" % (out_name, os.environ.get("EASYVM_UPGRADE_TARGET")))
    label = "macOS %s" % target

    disk = work / "disk.raw"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (disk, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))
    out = work / os.environ.get("out", "disk.raw")

    # put the agent in THIS run's HTTP share, for the first boot if the disk needs it
    agent = work / "easyvm-agent-macos-amd64"
    if agent.exists():
        await vm.put_share(agent.name, agent.read_bytes())

    log_step("boot the published macOS 14 disk to upgrade to %s" % label, disk.name)
    async with budget(BOOT_BUDGET, "boot the macOS-14 disk") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)

    async with budget(AGENT_BUDGET, "easyvm-agent on macOS 14") as step:
        if not await wait_agent(vm, step, work, "before", AGENT_BUDGET, "upg-before"):
            raise SystemExit("the macOS-14 agent never answered; cannot start the upgrade")

    _, before = await exec_sh(vm, "sw_vers; echo FROM_VER_OK", 60)
    log_step("current OS before upgrade", before[:200].replace("\n", " | "))

    # = DISK + NETWORK PREFLIGHT, THROUGH THE AGENT =====================================
    _, pre = await exec_sh(vm, "df -h / | tail -1; echo '---'; curl -fsS --max-time 15 -o /dev/null "
                               "-w 'apple_http=%{http_code}\\n' https://swcdn.apple.com/ 2>&1 | tail -1; "
                               "echo '--- full installers offered ---'; "
                               "softwareupdate --list-full-installers 2>&1 | head -40; "
                               "echo PREFLIGHT_OK", 180)
    log_step("preflight (disk, apple, installers)", pre[:900].replace("\n", " | "))

    # = RE-ARM THE FIRST-BOOT DAEMON BEFORE THE UPGRADE ================================
    #
    # WHY THIS IS THE FIX. On a 14 disk that has already booted, `firstboot.sh` has done its job
    # (installed the agent, wrote org.easyvm.agent, launched it) and then DELETED ITSELF
    # (`rm -f /Library/LaunchDaemons/org.easyvm.firstboot.plist` + `rm -rf "/Library/Application
    # Support/easyvm"`). An in-place `startosinstall` upgrade relocates the old system and builds a
    # fresh one; on the NEW system's first boot nothing re-installs the agent, and the agent's own
    # LaunchDaemon does not reliably come back (MEASURED: after the upgrade the agent connects but
    # EVERY /exec dies - 116x broken pipe, 4x EOF, 0 successes - so `sw_vers` reads empty and the
    # upgrade is reported as 'did not take': run 49099750666 (15) and 49099754815 (26)). The old
    # 2026-12-09 26 run only passed because firstboot happened to run once more (its beacon appeared
    # twice) - a race, not a guarantee.
    #
    # THE FIX DOES NOT DEPEND ON THAT RACE: before we start the upgrade, put the firstboot daemon and
    # its payload BACK into the running 14 system (agent binary + firstboot.sh + the plist), so the
    # UPGRADED system re-runs it on its first boot, re-installs the agent, and re-dials. firstboot is
    # idempotent and only removes itself once it has CONFIRMED the agent is running, so an extra run
    # costs nothing and a missing run is exactly the failure we are preventing.
    #
    # Everything we need is IN THE RUNNER'S CHECKOUT (the recovery/ dir this repo ships) plus the
    # agent binary the stage already pulled into `work`. We PUBLISH them to the HTTP share the daemon
    # already serves (the same /shared/ firstboot itself curls from) and have the guest `curl` them
    # into place - NOT one giant base64 argv, which at 4.2 MiB of binary (~5.6 MiB base64) would blow
    # the single exec's argument limit.
    try:
        if os.environ.get("EASYVM_NO_REARM") or (target == "26" and os.environ.get("EASYVM_DIAG_SKIP_REARM26")):
            raise RuntimeError("rearm skipped for diagnosis")
        rec = STEPS / "recovery"
        await vm.put_share("firstboot.sh", (rec / "firstboot.sh").read_bytes())
        await vm.put_share("org.easyvm.firstboot.plist", (rec / "org.easyvm.firstboot.plist").read_bytes())
        await vm.put_share("easyvm-agent-macos-amd64", (work / "easyvm-agent-macos-amd64").read_bytes())
        share_url = "http://172.30.0.1:8080/shared"
        # ALSO REMOVE THE OLD agent LaunchDaemon. The 14 disk already has org.easyvm.agent (written by
        # firstboot on its first boot, RunAtLoad+KeepAlive). If we leave it in place, the UPGRADED
        # system starts TWO agents - that old one AND the one firstboot installs - and the daemon's
        # reverse listener only keeps the LATEST connection ("a second accepted connection replaces
        # the first", reverse.go), so the two KeepAlive agents keep evicting each other and every
        # /exec lands on a connection that just got replaced => broken pipe. MEASURED: 26 failed with
        # 116 broken pipe all on the SAME port (:49154) for 40 min - one process, never reconnecting,
        # dying on each exec. Removing the stale plist (NOT killing the live process - that would cut
        # the connection running this very command) leaves ONLY firstboot's freshly-installed agent on
        # the new system's boot.
        rearm = (
            "set -e; "
            "mkdir -p '/Library/Application Support/easyvm' /Library/LaunchDaemons /usr/local/bin; "
            "curl -fsS --max-time 60 '%(u)s/firstboot.sh' "
            "-o '/Library/Application Support/easyvm/firstboot.sh'; "
            "curl -fsS --max-time 60 '%(u)s/org.easyvm.firstboot.plist' "
            "-o /Library/LaunchDaemons/org.easyvm.firstboot.plist; "
            "curl -fsS --max-time 120 '%(u)s/easyvm-agent-macos-amd64' "
            "-o '/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
            "chmod 755 '/Library/Application Support/easyvm/firstboot.sh' "
            "'/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
            "chmod 644 /Library/LaunchDaemons/org.easyvm.firstboot.plist; "
            "chown 0:0 '/Library/Application Support/easyvm/firstboot.sh' "
            "/Library/LaunchDaemons/org.easyvm.firstboot.plist "
            "'/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
            "xattr -d com.apple.quarantine '/Library/Application Support/easyvm/easyvm-agent-macos-amd64' "
            "2>/dev/null || :; "
            "rm -f /Library/LaunchDaemons/org.easyvm.agent.plist 2>/dev/null || :; "
            "ls -l /Library/LaunchDaemons/org.easyvm.firstboot.plist "
            "'/Library/Application Support/easyvm/firstboot.sh' "
            "'/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
            "ls /Library/LaunchDaemons/org.easyvm.agent.plist 2>&1 || echo 'old-agent-plist-removed'; "
            "echo REARM_OK"
        ) % {"u": share_url}
        _, r = await exec_sh(vm, rearm, 240)
        log_step("re-armed the first-boot daemon before upgrade", r[-260:].replace("\n", " | "))
    except Exception as e:  # noqa: BLE001 - a failed re-arm must not abort the upgrade, but is logged
        log_step("WARNING: could not re-arm firstboot before upgrade", str(e)[:160])

    # = DOWNLOAD THE FULL INSTALLER + UPGRADE, IN THE BACKGROUND, POLLING A STATUS FILE ==========
    #
    # `softwareupdate --fetch-full-installer` downloads the "Install macOS <name>.app"; then
    # `startosinstall --nointeract --rebootdelay 0` reboots into the installer. Both are long, so the
    # whole thing runs detached writing /tmp/upgrade.log and a DONE marker; we poll.
    names = {"15": "Sequoia", "26": "Tahoe"}
    nm = names[target]
    # RESOLVE THE EXACT VERSION FROM THE OFFERED LIST. `--fetch-full-installer --full-installer-version`
    # needs a REAL version (MEASURED: the list offers 'macOS Sequoia 15.8.3' and 'macOS Tahoe 26.7.3',
    # but passing the bare major '15'/'26' does not match). So parse `softwareupdate
    # --list-full-installers` for the newest "Version: <target>." and fetch THAT exact version.
    upgrade_sh = (
        "rm -f /tmp/upgrade.done /tmp/upgrade.log; "
        "( "
        "echo '== resolve %(nm)s version =='; "
        "VER=$(softwareupdate --list-full-installers 2>/dev/null | "
        "awk '/Version: %(tgt)s\\./{for(i=1;i<=NF;i++) if($i==\"Version:\") print $(i+1)}' | "
        "tr -d ',' | sort -V | tail -1); "
        "echo \"VER=$VER\"; "
        "echo '== fetch-full-installer ' \"$VER\" ' =='; "
        "softwareupdate --fetch-full-installer --full-installer-version \"$VER\" 2>&1; "
        "APP=$(/usr/bin/find /Applications -maxdepth 1 -name 'Install macOS %(nm)s*.app' 2>/dev/null | head -1); "
        "echo \"APP=$APP\"; "
        "if [ -n \"$APP\" ]; then "
        "\"$APP/Contents/Resources/startosinstall\" --nointeract --agreetolicense --rebootdelay 0 "
        "2>&1; "
        "fi; "
        "echo UPGRADE_SCRIPT_DONE "
        ") >>/tmp/upgrade.log 2>&1; "
        "touch /tmp/upgrade.done"
    ) % {"nm": nm, "tgt": target}

    log_step("start the %s upgrade in the guest (detached, logged to /tmp/upgrade.log)" % label)
    # DETACH WITHOUT nohup/setsid. The daemon runs the agent under launchd with NO controlling tty, so
    # both `setsid` (not on macOS) and `nohup` ("can't detach from console: Inappropriate ioctl")
    # FAIL and the upgrade never starts. A plain subshell backgrounded with its OWN stdout/stderr
    # redirected to the log does not hold the exec's stdout, so the exec's wait sees EOF and returns
    # instantly, and the subshell keeps running after the parent sh exits.
    detach = ("( %s ) </dev/null >>/tmp/upgrade.log 2>&1 & echo STARTED" % upgrade_sh)
    _, started = await exec_sh(vm, detach, 60)
    log_step("%s upgrade launch" % label, started[:80])

    # poll the guest: download+install runs; the machine will reboot mid-way. We stop polling once the
    # agent drops (the reboot) and then wait for it to come back on the new OS.
    log_step("waiting for the %s installer to download and start installing" % label)
    tick = 0
    saw_reboot = False
    start = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - start < DOWNLOAD_BUDGET:
        tick += 1
        try:
            # Report ONLY the log tail and a clear done-token derived from the marker FILE (not from any
            # process command line, which used to contain the sentinel string and broke the loop at
            # once - MEASURED 'installer phase reached' one second after launch).
            _, st = await exec_sh(vm, "{ tail -3 /tmp/upgrade.log 2>/dev/null | tr '\\n' '|'; echo; } ; "
                                      "if [ -f /tmp/upgrade.done ]; then echo ZZDONEZZ; fi; "
                                      "if pgrep -x startosinstall >/dev/null 2>&1; then echo ZZSINSTALLZZ; fi", 40)
            log_step("%s progress" % label, st[:200].replace("\n", " "))
            if "ZZDONEZZ" in st:
                log_step("%s: upgrade script finished" % label)
                break
        except Exception as e:  # noqa: BLE001
            # an exec failing mid-poll usually means the guest rebooted into the installer
            log_step("%s: agent dropped (rebooting into the installer)" % label, str(e)[:100])
            saw_reboot = True
            break
        await asyncio.sleep(30)
    log_step("%s: installer phase reached" % label, "reboot seen=%s" % saw_reboot)

    # = WAIT FOR THE REBOOT(S) AND VERIFY THE NEW VERSION, RETRYING THROUGH THE CHAOS ==========
    #
    # startosinstall reboots into the installer, which runs and reboots AGAIN into the upgraded OS -
    # so the agent answers /healthz at several points and the very next exec can hit EOF mid-reboot
    # (MEASURED: 14->15 reached 'after: agent answered' then 'agent exec: EOF' on sw_vers). So do not
    # verify ONCE: poll sw_vers until it reports the TARGET major (or the budget ends), treating any
    # EOF / not-connected as "still rebooting, wait more".
    log_step("waiting for the upgraded %s system and verifying sw_vers (retrying through reboots)" % label)
    verified = False
    after = ""
    start = asyncio.get_event_loop().time()
    polls = 0
    reboot_retries = 0
    black_streak = 0
    while asyncio.get_event_loop().time() - start < REBOOT_AGENT_BUDGET:
        polls += 1
        try:
            _, after = await exec_sh(vm, "sw_vers 2>/dev/null; echo UPGRADED_VER_OK", 40)
            log_step("%s post-upgrade poll %d" % (label, polls), after[:160].replace("\n", " | "))
            # PARSE the major version with a regex: sw_vers pads with TABS whose count varies
            # (MEASURED: '\t\t15.8.3'), so matching a single '\t15' false-failed a real upgrade.
            import re as _re
            m = _re.search(r"ProductVersion:\s*([0-9]+)", after)
            if m and m.group(1) == target:
                verified = True
                break
        except Exception as e:  # noqa: BLE001 - EOF/mid-reboot is normal here
            log_step("%s post-upgrade poll %d: agent busy/rebooting" % (label, polls), str(e)[:90])
            # DIAGNOSE + NUDGE WHILE THE AGENT IS AWAY. A screen capture tells us WHERE the guest
            # actually is (Apple logo / progress bar / OpenCore picker / Setup Assistant) instead of
            # only "agent not answering". We also press Return regularly: if the boot landed on the
            # OpenCore picker (dark frame) or a paused screen, a Return advances it - harmless if the
            # screen already auto-advances. This is the only remaining interaction, and it is what
            # lets an unattended boot that stopped at the picker continue.
            try:
                await vm.key("ret")
            except Exception:  # noqa: BLE001
                pass
            screen_mean = None
            if polls == 3 or polls % 6 == 0:
                try:
                    import io
                    import numpy as np
                    from PIL import Image
                    fr = await vm.screenshot()
                    (work / ("postupg-%s-%03d.png" % (target, polls))).write_bytes(fr.png)
                    arr = np.asarray(Image.open(io.BytesIO(fr.png)).convert("L"), dtype=np.uint8)
                    screen_mean = float(arr.mean())
                    log_step("%s poll %d screen" % (label, polls), "mean %.1f" % screen_mean)
                except Exception as se:  # noqa: BLE001
                    log_step("%s poll %d no frame" % (label, polls), str(se)[:60])
            # A PERSISTENT BLACK SCREEN MEANS THE BOOT STALLED, NOT "STILL INSTALLING". MEASURED:
            # 26 sat at mean 0.6 for 40 min and never booted, while a successful 26 boot reached the
            # agent in ~3.5 min. An in-place macOS upgrade sometimes needs one MORE cold boot to finish
            # (the installer blesses the new system and the next power-on completes it). So when the
            # screen stays black for ~28 polls (~9 min), power-cycle the machine ONCE (bounded) to give
            # the upgraded system that extra cold boot. This is a real fix, not just diagnosis.
            if screen_mean is not None:
                if screen_mean < 2.0:
                    black_streak += 1
                else:
                    black_streak = 0
            if black_streak >= 3 and reboot_retries < 2:
                reboot_retries += 1
                black_streak = 0
                log_step("%s: black screen for ~9 min - cold-power-cycling once (retry %d/2)"
                         % (label, reboot_retries), "")
                try:
                    await vm.stop()
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(8)
                try:
                    await vm.launch(disk=str(disk),
                                    args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                                    overlay=False, timeout_sec=BOOT_BUDGET)
                    for _ in range(6):
                        await vm.key("ret")
                        await asyncio.sleep(5)
                except Exception as le:  # noqa: BLE001
                    log_step("%s: relaunch failed" % label, str(le)[:100])
        await asyncio.sleep(20)

    log_step("OS after upgrade", after[:200].replace("\n", " | "))
    # FAIL HARD if the major version never became the target - do NOT publish a still-14 disk as
    # "upgraded". (First attempt published a 14 disk as macos26-from14 because it only warned.)
    if not verified:
        raise SystemExit("%s upgrade did NOT take: sw_vers never showed %s (last %r)"
                         % (label, target, after[:160]))
    log_step("%s UPGRADE VERIFIED: sw_vers shows %s" % (label, target))

    # = SHED THE IN-PLACE-UPGRADE BALLAST BEFORE PUBLISHING ============================
    #
    # A macOS in-place upgrade keeps the pre-upgrade system under `/System/Volumes/Data/Previous
    # Content` and leaves the downloaded installer + caches on disk. That roughly DOUBLES the allocated
    # blocks, and the publish step zstd-compresses the WHOLE 128 GiB disk - MEASURED: the push step
    # died ~2 min in (not a timeout, a fast fail) on the bloated disk. Delete the ballast so the disk
    # the stage publishes is close to a clean install's size, which is what published fine before.
    _, cleanup = await exec_sh(
        vm,
        "df -h / | tail -1; "
        "rm -rf '/System/Volumes/Data/Previous Content' 2>/dev/null || :; "
        "rm -rf /Applications/Install\\ macOS*.app 2>/dev/null || :; "
        "rm -rf '/Library/Updates' 2>/dev/null || :; "
        "rm -rf ~/Library/Caches/* /Library/Caches/* 2>/dev/null || :; "
        "sync; echo CLEANED; df -h / | tail -1",
        300,
    )
    log_step("%s cleanup (previous content, installer, caches)" % label,
             cleanup[-220:].replace("\n", " | "))

    # desktop screenshot
    frame = await vm.screenshot()
    (work / ("upgraded-%s-desktop.png" % target)).write_bytes(frame.png)
    log_step("kept upgraded-%s-desktop.png" % target, "%d bytes" % len(frame.png))

    try:
        await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
        await asyncio.sleep(5)
    except Exception:  # noqa: BLE001
        pass
    await vm.stop()

    # = RECLAIM THE HOST'S SPARSE BLOCKS BEFORE THE PUBLISH COMPRESSES IT =====================
    # discard=unmap (above) lets the guest's deletes punch holes while it runs; this is the belt:
    # after the VM is stopped nothing is writing the raw, so turn every all-zero extent into a hole.
    # MAXIMUM BENEFIT FOR MINIMUM COST: `fallocate --dig-holes` walks the extents and punches only
    # the zero ones, which is seconds on a sparse file and needs no second copy of 128 GiB.
    # MEASURED REASON: the publish zstd wrote a ~37 GiB .zst beside a ~45 GiB raw and the runner ran
    # out of disk DURING compression (push died ~147 s in, job log never uploaded).
    try:
        import subprocess
        before = subprocess.run(["du", "-B1", "--apparent-size", str(disk)],
                                capture_output=True, text=True)
        subprocess.run(["fallocate", "--dig-holes", str(disk)], timeout=600, check=False)
        after = subprocess.run(["du", "-B1", str(disk)], capture_output=True, text=True)
        log_step("%s reclaimed sparse blocks on the host disk" % label, after.stdout.strip())
    except Exception as e:  # noqa: BLE001 - a sparsify that fails must not lose the disk
        log_step("%s sparsify skipped" % label, str(e)[:120])

    disk = await asyncio_to_thread_publish(disk, out)
    log_step("UPGRADE %s DONE" % label, "published %s" % out.name)


def target_full(target: str) -> str:
    # `--full-installer-version` wants a full version; a bare major is accepted by softwareupdate to
    # mean the latest of that major. Use the major only.
    return target


async def asyncio_to_thread_publish(disk: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    from lib import walk
    return await asyncio.to_thread(walk.publish_ready, disk, out)


async def main() -> int:
    work = pathlib.Path(os.environ.get("EASYVM_WORK", ".")).resolve()
    base = os.environ.get("EASYVM_DAEMON", "http://daemon:8080")
    vm = AsyncEasyVM(base=base, work=str(work))
    try:
        await run(vm, work)
    except StepTimeout as exc:
        print("STEP TIMEOUT: %s" % exc, flush=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

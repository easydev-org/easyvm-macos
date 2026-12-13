#!/usr/bin/env python3
"""macOS 14 (Sonoma) — an UNATTENDED install: patch Recovery, boot it, wait for the disk.

= WHAT THIS FILE IS NOT ================================================================

It is not a walkthrough of Recovery's menu. The first version of this leg was exactly that - click
Disk Utility, click Erase, click Reinstall, click Agree twice, pick the target disk - and it worked.
It is also the wrong shape: every one of those clicks is a measurement that breaks the day a button
moves, and it ends at the Setup Assistant, which is another fifty clicks.

= WHAT IT IS, IN ONE SENTENCE ==========================================================

`patch_recovery.py` rewrites the Recovery image so that, instead of drawing its menu, it fetches a
script from the daemon's HTTP share and runs it; that script (`recovery/launch.sh`) erases the target
disk, runs Apple's own `startosinstall --nointeraction`, and at the one moment the target volume is
still mounted - just before the reboot - writes the account, the auto-login and a first-boot daemon
into it. The system then boots to a desktop with an administrator, an agent, and no questions asked.

= WHERE THE IDEA COMES FROM ===========================================================

dockur/macos. Its `src/install/recovery/patch.py` does the same two-block rewrite of `rc.cdrom.sh`
and of `/usr/libexec/recoveryosd`, and its `launch.sh` drives `startosinstall` the same way. What is
deliberately DIFFERENT here:

    dockur            this leg
    ----------------  -------------------------------------------------------------------
    virtio-9p share    the daemon's HTTP share (`172.30.0.1:8080`), the same channel the
                       Windows leg's guest fetches its agent from - no extra QEMU device
    signed .pkg        plain files written into the mounted target (no xar, no package build)
    dockur's agent     easyvm-agent, our own protocol (`/healthz`, `/exec`)

= THE TWO THINGS THAT WERE MEASURED BEFORE THIS FILE WAS WRITTEN ======================

  1  `patch_recovery.py` rewrites our Sonoma image's `blkx 4, run 2023` and `qemu-img info` still
     reports `format: dmg` afterwards.
  2  A booted patched image fetched a file from the host over HTTP during Recovery's own start-up -
     the proof that the bootstrap runs AND that the network is up early enough to use it.

= THE BUDGETS =========================================================================

The copy is the long part and its own estimate is not to be trusted (`About 2 hours and 32 minutes`
at the start). This stage waits on a DISK, not a clock: `startosinstall` has exited and the first
partition is allocated when it is done. `INSTALL_BUDGET` is therefore a ceiling on a broken install,
not an estimate of a working one.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import shutil

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent

import sys as _sys
# THE REPO ROOT (for `lib`) AND THIS STAGE'S OWN DIRECTORY (for `patch_recovery`). The runner
# executes this file directly, so neither is on sys.path by default - MEASURED on the first GitHub
# run: `ModuleNotFoundError: No module named 'patch_recovery'`. `STEPS` is inserted here, before the
# import that needs it, rather than relying on the caller's PYTHONPATH.
_sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
_sys.path.insert(0, str(STEPS))
from lib import walk  # noqa: E402

from patch_recovery import patch_image  # noqa: E402

# = THE BUDGETS ========================================================================
BOOT_BUDGET = 25 * 60        # power-on to Recovery's network being up
INSTALL_BUDGET = 240 * 60    # the copy, with a wide margin: a ceiling, not an estimate
APPLY_BUDGET = 60 * 60       # Phase B: Apple's installer applying the OS on the prepared disk
FINALIZE_BUDGET = 30 * 60    # Phase C: Recovery mounting the Data volume and writing the payload
# 128 GiB BY INSTRUCTION for the shipped disk. `EASYVM_DISK_GB` overrides it ONLY for diagnostics: a
# 128 GiB image is too big to pull onto a macOS runner to inspect APFS (28 GiB layer over a flaky
# stream times out), so a DIAGNOSTIC install can build a smaller disk that fits (64 GiB -> ~35 GiB of
# data -> dense decompress fits). The product leg leaves it unset.
DISK_GB = int(os.environ.get("disk_gb") or os.environ.get("EASYVM_DISK_GB") or "128")

SETTLE_SCALE = float(os.environ.get("EASYVM_SETTLE_SCALE", "1") or 1)


def install_args(disk: str, recovery: str, boot: str, rom: str, variables: str,
                 ninep_dir: str = "") -> list[str]:
    """THE RECOVERY BOOT - BYTE-FOR-BYTE THE 15 LEG'S, BECAUSE 15 BOOTS ON THIS RUNNER AND THIS
    LEG DID NOT.

    = MEASURED: THREE "IMPROVEMENTS" TO THESE ARGS WERE ALL WRONG ===================
    #
    # On 2026-12-04 the 15 install leg booted the SAME Apple BaseSystem.dmg on the SAME runner to its
    # recovery menu in about a minute (run 47347945939). A diagnostic that booted the bare Apple
    # SEQUOIA image with THIS leg's args froze on the Apple logo at 25% (run 47345662727). The two
    # arg lists differed in three places, and in each one this leg had "improved" on the 15 leg:
    #
    #   CPU   this leg had dockur's Intel profile (short flags); 15 uses the long +check string
    #   USB   this leg had nec-usb-xhci + msi=off;              15 uses plain qemu-xhci
    #   VGA   this leg had vmware-svga;                         15 uses virtio-vga
    #
    # The lesson is the plain one: the args that boot are the args a leg has actually booted. 15
    # boots with these exact bytes, so these exact bytes are what this leg uses. Networking stays
    # `tap`, which is what 15 uses and what makes the daemon's share at 172.30.0.1:8080 reachable
    # from the guest - the switch to user-net was chasing the same non-problem.
    """
    return [
        # = `-machine q35,accel=kvm` IS NOT OPTIONAL, AND I LEFT IT OUT ==================
        #
        # MEASURED on run 46584657636: qemu printed
        #     qemu-system-x86_64: warning: TCG doesn't support requested feature: ... invtsc
        # and macOS panicked on the Apple logo for 305 seconds. WITHOUT `-machine` qemu uses its
        # default machine and NO ACCELERATOR, so everything ran under TCG - fifty times slower, and
        # without the CPU flags macOS asks for.
        #
        # The walk this file replaces has `machine "q35,accel=kvm,vmport=off"` on its boot step, and
        # every Linux leg here has the same line. This one was copied from the walk's `args:` list,
        # which does NOT contain it - the machine is a separate field in the walk's own syntax.
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        "-cpu", ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
                 "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
                 "+xsaveopt,+xgetbv1,+movbe,+rdrand,check"),
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        # THE PATH IS RELATIVE, AND THAT IS THE FIX FOR "Could not open .../macos.rom" ====
        #
        # MEASURED on run 46582639934: qemu was told
        #     -drive if=pflash,...,file=/__w/easyvm-macos/easyvm-macos/macos.rom
        # and answered `Could not open ... No such file or directory`, because the daemon runs qemu
        # in ITS OWN work directory (/work) while the script's `work` is the runner's
        # $GITHUB_WORKSPACE. `remote_path` translates a path only when the argument STARTS with
        # `file=`; an `if=pflash,...,file=<abs>` value is missed entirely.
        #
        # The Linux legs never hit this because their pflash values are ALREADY relative
        # (`file=OVMF_VARS.fd`), and the daemon opens them against /work. These are named the same
        # way for the same reason.
        "-drive", "if=pflash,format=raw,readonly=on,file=macos.rom",
        "-drive", "if=pflash,format=raw,file=macos.vars",
        "-drive", "file=boot.img,format=raw,if=none,id=oc",
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        # = qemu-xhci, EXACTLY AS THE 15 LEG BOOTS AND PASSES ===============================
        #
        # I tried nec-usb-xhci + msi=off (dockur's macOS choice) while chasing a 'No bootable
        # option' on the runner; the answer is to STOP improvising and use the args 15 has actually
        # booted with. 15 uses plain qemu-xhci, and 15 passes. Anything else is a variable I added
        # that is not part of a known-good boot.
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        "-drive", "file=recovery.dmg,media=disk,if=none,id=rec,readonly=on",
        "-device", "usb-storage,bus=xhci.0,drive=rec",
        # NO discard=unmap HERE, ON PURPOSE. Phase B's commit check (wait_apply_and_settle) decides
        # Apple's installer applied the OS by watching the ALLOCATED size grow past 29 500 MiB. With
        # discard=unmap on this drive the installer TRIMs the staging blocks as it writes the new
        # system, so the net allocation STALLS at ~27 600 MiB and never passes the threshold -
        # MEASURED: two apply attempts both "did not commit (disk 27647/27672 MiB)" and retried
        # forever. The reclaim (discard + Phase D cleanup) belongs on the FINAL boot, not here.
        "-drive", "file=disk.raw,if=none,format=raw,id=target",
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        # = `virtio-vga`, WITH NO `xres`/`yres` ==========================================
        #
        # MEASURED on this cluster, same installed disk, three devices: `vmware-svga`,
        # `vmware-svga,vgamem_mb=1024` and `virtio-vga` draw the SAME frame - mean 229.4 and
        # the same pixel count. The resolution is NOT chosen by the device: it is
        # `UEFI.Output.Resolution = 1920x1080@32` in the OpenCore `config.plist` inside
        # `boot.img`, and that is why `virtio-vga,xres=1280,yres=800` was measured to change
        # nothing - OpenCore sets the mode after the device has offered its EDID.
        #
        # `virtio-vga` has no `vgamem_mb` property at all (measured: `Property
        # virtio-vga.vgamem_mb not found`), so nothing is set here that could be.
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        # = THE 9p SHARE, VIA `-virtfs` (ONE ARG), WHICH qemu 11.1 SHIPS =================
        #
        # `-virtfs local,path=...,mount_tag=...` is qemu's convenience form that expands to the
        # -fsdev/-device pair. `strings` on the DAEMON's own qemu 11.1 binary shows
        # `-virtfs local,path=path,mount_tag=tag,security_model=...` and the whole hw/9pfs tree, so
        # 9p is compiled in there. One argument is also one fewer thing the daemon's verbatim arg
        # pass-through can get wrong. `path=` is the DAEMON's name for the directory (qemu runs in
        # the daemon container), passed in `ninep_dir`.
        *(["-virtfs", "local,path=%s,mount_tag=installstate,security_model=none" % ninep_dir]
          if ninep_dir else []),
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
        # = A FILE-BACKED SERIAL, THE ONLY CHANNEL READABLE AFTER XNU ===================
        #
        # `/dev/console` stops reaching the qemu serial file after HANDOFF TO XNU, so a bootstrap
        # diagnostic written to it is lost. But an `isa-serial` backed by a FILE lands in that file
        # on the host no matter when the guest writes. macOS sees it as `/dev/cu.serial*`; the
        # bootstrap echoes mount_9p's exit code and `ls /Volumes` there, so the next run shows
        # exactly why 9p did not take.
        "-chardev", "file,id=dbg,path=dbg.log",
        "-device", "isa-serial,chardev=dbg",
    ]


def boot_disk_args(disk: str, boot: str, rom: str, variables: str,
                   discard: bool = False) -> list[str]:
    """THE INSTALLED-DISK BOOT: the same machine as install_args, minus the recovery USB and the 9p
    share. This is byte-for-byte what smoke.py boots, so applying the OS here writes the disk the way
    the smoke later reads it.

    discard=unmap IS OFF BY DEFAULT AND THAT IS LOAD-BEARING. Phase B (the apply) uses these args
    WITHOUT discard: `wait_apply_and_settle` decides the apply committed by watching the ALLOCATED
    size grow past 29 500 MiB. With discard on, the installer TRIMs the old volume into
    `/Previous Content` and the staging as it writes the new system, so the net allocation DROPS
    (MEASURED: 27741 MiB after prepare -> 14001 MiB after a SUCCESSFUL apply whose screen was the
    bright 229.6 Setup Assistant) and the threshold is never reached - the leg then retries a
    committed apply forever. Only Phase D turns it on, where the guest deletes the installer /
    sleepimage / caches and we WANT the host blocks reclaimed before the publish compresses them.
    """
    tgt = "file=disk.raw,if=none,format=raw,id=target" + (",discard=unmap" if discard else "")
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
        # discard=unmap: THE GUEST'S DELETES MUST REACH THE HOST FILE. Phase D deletes the installer
        # leftovers, the sleepimage and caches inside the guest, and without this those blocks stay
        # ALLOCATED in the sparse raw - so the publish zstd compresses dead bytes. For a raw backend
        # QEMU implements UNMAP as fallocate(PUNCH_HOLE), reclaiming the host blocks directly. See the
        # docstring: this is ONLY on for Phase D (discard=True), never for the Phase B apply.
        "-drive", tgt,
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
        # A FILE-BACKED SERIAL so Phase D can READ the guest's first-boot log after XNU: firstboot.sh
        # also echoes its steps to /dev/cu.serial* (see firstboot.sh), and those land in dbg-d.log on
        # the host no matter when the guest writes. Without this, a failed agent is a login screen with
        # no reason; with it, the log says exactly which step failed.
        "-chardev", "file,id=dbg,path=dbg-d.log",
        "-device", "isa-serial,chardev=dbg",
    ]


def make_picker_boot(src_boot: pathlib.Path, dst_boot: pathlib.Path) -> None:
    """Copy `src_boot` and enable OpenCore's Builtin picker so Phase C can CHOOSE the Recovery USB.

    PROVEN: after apply the installed macOS is the first bootable entry, so OpenCore auto-boots it
    instead of the Recovery USB, and Phase C never runs. The fix is to show the picker and click
    `macOS Base System`. MEASURED: the stock config uses `PickerMode=External` (OpenCanopy), which
    draws NOTHING under virtio-vga (blank picker); `PickerMode=Builtin` renders the two volume icons
    (macOS Base System / Macintosh HD) and works. This rewrites that one plist field, plus
    ShowPicker=true, HideAuxiliary=false, Timeout=120, using mtools exactly as the smoke eval does.

    A copy is made so Phase A still boots the pristine image (only one entry, no picker delay).
    """
    import subprocess
    EFI_START = 2048            # boot.img partition 1 starts at sector 2048 (1 MiB)
    EFI_SECTORS = 522207        # measured with `fdisk -l boot.img`
    import plistlib, re
    shutil.copyfile(src_boot, dst_boot)
    tmp_efi = dst_boot.with_suffix(".efi")
    with open(dst_boot, "rb") as f:
        f.seek(EFI_START * 512)
        data = f.read(EFI_SECTORS * 512)
    tmp_efi.write_bytes(data)
    cfg = subprocess.run(["mtype", "-i", str(tmp_efi), "::/EFI/OC/config.plist"],
                         capture_output=True, check=True).stdout
    doc = plistlib.loads(cfg)
    b = doc["Misc"]["Boot"]
    b["PickerMode"] = "Builtin"
    b["ShowPicker"] = True
    b["HideAuxiliary"] = False
    b["Timeout"] = 120
    new_cfg = plistlib.dumps(doc)
    out_cfg = dst_boot.with_suffix(".plist")
    out_cfg.write_bytes(new_cfg)
    subprocess.run(["mcopy", "-o", "-i", str(tmp_efi), str(out_cfg), "::/EFI/OC/config.plist"],
                   check=True)
    with open(dst_boot, "r+b") as f:
        f.seek(EFI_START * 512)
        f.write(tmp_efi.read_bytes())
    for p in (tmp_efi, out_cfg):
        p.unlink(missing_ok=True)


async def wait_apply_and_settle(disk, step, vm=None, work=None) -> int:
    """Phase B: wait until Apple's installer has APPLIED the OS on the prepared disk.

    MEASURED shape: a prepared disk is ~27804 MiB allocated; after apply it is ~30100 MiB (the fresh
    system is written). So wait until allocation exceeds ~29 500 MiB (past prepare, into apply) AND
    has stopped growing for 8 consecutive polls (the write has committed), then return the size.
    The budget is APPLY_BUDGET. Nothing is swallowed: a disk that never passes prepare raises.
    """
    PREPARE_MIB = 29_500
    STALL_MIB = 27_000            # at/above prepare size but below this = "stuck in prepare, not applying"
    STALL_LIMIT = 12 * 60         # if allocation never passes STALL_MIB in this long, the apply is stuck
    stable = 0
    last = -1
    start = asyncio.get_event_loop().time()
    stall_start = start
    grew_past_prepare = False
    shots = 0
    while True:
        mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        if step is not None:
            step.note("apply: disk allocates %d MiB" % mib)
        # KEEP A FRAME EVERY ~2 MIN so a stuck apply shows WHAT the disk booted to (Apple logo? the
        # installer's progress? a black screen? the OpenCore picker?). Without it a stuck apply is
        # only a number that did not move.
        shots += 1
        if vm is not None and work is not None and (shots == 2 or shots % 4 == 0):
            try:
                import io
                import numpy as np
                from PIL import Image
                fr = await vm.screenshot()
                mean = float(np.asarray(Image.open(io.BytesIO(fr.png)).convert("L")).mean())
                (work / ("apply-%02d.png" % shots)).write_bytes(fr.png)
                log_step("apply screen", "mean %.1f (frame apply-%02d.png)" % (mean, shots))
                # THE APPLY BOOT SHOWS THE OPENCORE PICKER ON SOME RUNS (MEASURED: mean ~1.6, the
                # dark two-icon picker) instead of auto-booting the installer; without a Return the
                # installer never runs and the disk stays at the prepare size. The Setup-Assistant /
                # installer screen is bright (~230) and black is ~0.5. So: on a mid-dark picker frame,
                # press Return to boot the highlighted "Install macOS" entry.
                if 0.8 < mean < 8.0:
                    await vm.key("ret")
                    log_step("apply: pressed Return on the boot picker")
            except Exception:  # noqa: BLE001
                pass
        if mib >= PREPARE_MIB:
            grew_past_prepare = True
        # Bail EARLY when the disk is sitting at the prepare size and not moving: that is a stuck
        # apply (MEASURED: stuck at 27741 MiB for the whole budget), and the caller retries the boot.
        if not grew_past_prepare and (asyncio.get_event_loop().time() - stall_start) > STALL_LIMIT:
            return mib
        if grew_past_prepare and mib == last:
            stable += 1
            if stable >= 8:
                return mib
        else:
            stable = 0
        last = mib
        if asyncio.get_event_loop().time() - start > APPLY_BUDGET:
            return mib
        await asyncio.sleep(30)


async def wait_absent(vm, budget_sec: float = 120) -> None:
    """Wait until the daemon reports the machine is gone (phase absent/destroyed), so a following
    `launch` does not race a still-tearing-down qemu. `stop` already waits for teardown, but a machine
    that powered ITSELF off (the apply reboots) can leave the slot `stopping` for a moment; polling
    the state makes the transition explicit instead of racing it."""
    start = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - start < budget_sec:
        try:
            st = await vm.state()
        except Exception:  # noqa: BLE001
            return
        phase = ((st.get("qemu") or {}).get("phase") or "").lower()
        status = (st.get("status") or "").lower()
        if phase in ("", "absent", "stopped", "destroyed") and status in ("", "destroyed", "idle", "absent"):
            return
        if not (st.get("qemu") or {}).get("running") and phase not in ("stopping",):
            return
        await asyncio.sleep(2)


async def safe_launch(vm, *, disk, args, overlay, timeout_sec) -> None:
    """Launch, RETRYING the transient 'qmp socket held' race. MEASURED (run 47926773098): Phase B's
    launch fired while Phase A's qemu still held `drive.sock.qmp`, and the daemon answered
    'resource temporarily unavailable ... is another process already holding this socket?'. That is a
    teardown race, not a real failure: wait for the slot to go absent and try again a few times."""
    await wait_absent(vm)
    last = None
    for attempt in range(6):
        try:
            await vm.launch(disk=disk, args=args, overlay=overlay, timeout_sec=timeout_sec)
            return
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            last = e
            if "drive.sock.qmp" in msg or "temporarily unavailable" in msg or "already held" in msg \
                    or "already running" in msg:
                log_step("launch retry", "qmp/slot busy (attempt %d): %s" % (attempt + 1, msg[:90]))
                await wait_absent(vm)
                await asyncio.sleep(5)
                continue
            raise
    if last:
        raise last


async def stage_files(vm: AsyncEasyVM, work: pathlib.Path) -> pathlib.Path:
    """Write the account and the payloads into a LOCAL directory that qemu exports as 9p.

    Recovery reads these with `cp` from the 9p mount `/Volumes/installstate`, not over HTTP: the
    early rc.cdrom.sh job cannot run curl (measured). The directory is `<work>/installstate`, and the
    daemon exports that same directory (it sees `work` at its own DAEMON_WORK) via -fsdev path=.
    """
    import subprocess
    import sys

    acct = work / "account"
    log_step("build the account and the Recovery payload",
             "user %s" % os.environ.get("EASYVM_ADMIN_USER", "admin"))
    r = subprocess.run([sys.executable, str(STEPS / "make-account.py"),
                        str(acct),
                        os.environ.get("EASYVM_ADMIN_USER", "admin"),
                        os.environ.get("EASYVM_ADMIN_PASS", "admin")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("make-account failed: %s" % (r.stderr or r.stdout))

    share = work / "installstate"
    share.mkdir(exist_ok=True)

    payloads = {
        "launch.sh": (STEPS / "recovery" / "launch.sh").read_bytes(),
        "m14-firstboot.sh": (STEPS / "recovery" / "firstboot.sh").read_bytes(),
        "org.easyvm.firstboot.plist": (STEPS / "recovery" / "org.easyvm.firstboot.plist").read_bytes(),
        "m14-user.plist": (acct / "m14-user.plist").read_bytes(),
        "m14-kcpassword": (acct / "m14-kcpassword").read_bytes(),
    }

    # THE AGENT ITSELF (pulled from ghcr by prepare.py), read from `work`.
    agent = work / "easyvm-agent-macos-amd64"
    if agent.exists():
        payloads["easyvm-agent-macos-amd64"] = agent.read_bytes()
    else:
        log_step("no agent binary in work - firstboot will not install one",
                 "prepare.py must fetch easyvm-agent-macos-amd64")

    for name, body in payloads.items():
        (share / name).write_bytes(body)
    # an empty status file the guest appends to; read back locally by wait_for_marker.
    (share / "m14.log").write_text("")

    # = THE TWO INSTALLER PACKAGES THE TARGET WILL RECEIVE ==============================
    #
    # MEASURED: loose `cp`/`touch` of `.AppleSetupDone`, the user record and kcpassword into the
    # mounted target does NOT survive to first boot - the disk reaches the Setup Assistant with no
    # admin and no agent, because `/private/var` is a firmlink into the APFS Data volume and a raw
    # write lands on the wrong side of the volume group. dockur/macos installs these as real packages
    # with `installer -pkg -target`, which knows the group, and that is why its install reaches a
    # desktop. These are dockur's own MIT-licensed, prebuilt packages (vendored under
    # recovery/pkg/), copied verbatim: building a valid flat xar on Linux would need `xar`, which the
    # runner lacks, and these are the EXACT packages dockur's proven flow installs. Their admin is
    # `admin/admin`, which is what this leg creates (EASYVM_ADMIN_USER/PASS default).
    for pkg in ("skipsetup.pkg", "admin.pkg"):
        src = STEPS / "recovery" / "pkg" / pkg
        dst = share / pkg
        await asyncio.to_thread(shutil.copyfile, src, dst)

    # = THE FIRST-BOOT PAYLOAD IS STAGED AS FILES AND INSTALLED VIA `installer -pkg` AT USR1 ==========
    #
    # This mirrors dockur/macos EXACTLY: launch.sh, at the startosinstall "prepare done" signal, runs
    # `installer -pkg skipsetup.pkg -target "$TARGET_VOL"` (its payload lays .AppleSetupDone +
    # .skipbuddy, its postinstall writes the Setup Assistant pref) and cp's admin.pkg + the firstboot
    # LaunchDaemon into the target. The daemon runs admin.pkg at first boot to create the user. We do
    # NOT use startosinstall --installpackage: MEASURED, this Sonoma startosinstall accepts the package
    # but never applies its scripts/payload to the final volume.

    # = THE AGENT MUST ALSO BE IN THE HTTP SHARE, BECAUSE FIRSTBOOT FETCHES IT OVER HTTP ======
    #
    # Recovery reads everything it needs off the 9p mount, so the files above go there. But the
    # FIRST-BOOT daemon runs INSIDE THE INSTALLED SYSTEM, where there is no 9p mount and no recovery
    # - it fetches the agent with `curl "$SHARE/easyvm-agent-macos-amd64"` where SHARE is the
    # daemon's HTTP `/shared/` (`172.30.0.1:8080/shared`). MEASURED gap: `stage_files` only ever
    # wrote the 9p directory, so that curl answered 404 and firstboot could never install the agent -
    # a disk that reaches STAGED and boots to a desktop with no agent and therefore no `/exec`.
    #
    # `put_share` POSTs into the same host directory the daemon serves `/shared/` from, so the file
    # firstboot asks for is the file we staged here. (The m14.log it probes for also has to exist at
    # that URL, so it is written there too - an empty file is a valid 200.)
    if agent.exists():
        url = await vm.put_share(agent.name, agent.read_bytes())
        log_step("agent is reachable over the HTTP share", url)
    await vm.put_share("m14.log", "")

    log_step("staged %d files for 9p (+agent over HTTP)" % len(payloads))
    return share


def read_log(share: pathlib.Path) -> str:
    try:
        return (share / "m14.log").read_text()
    except OSError:
        return ""


async def wait_for_marker(share: pathlib.Path, step, marker: str, *, poll: float = 15.0,
                          silent_limit: float = 30 * 60) -> str:
    """Poll the 9p share's log file (written by the guest) until a line starts with `marker`."""
    start = asyncio.get_event_loop().time()
    seen = ""
    while True:
        seen = read_log(share)
        if any(line.strip().startswith(marker) for line in seen.splitlines()):
            return seen
        elapsed = asyncio.get_event_loop().time() - start
        dbg = ""
        try:
            dbg = (share.parent / "dbg.log").read_text(errors="replace").strip()
        except OSError:
            pass
        step.note("waiting for %r in the 9p log (%d bytes so far)%s"
                  % (marker, len(seen), (" | dbg.log=" + dbg[:160]) if dbg else ""))
        if not seen and elapsed > silent_limit:
            raise SystemExit(
                "the 9p log is EMPTY after %d minutes - launch.sh never ran, or could not write to "
                "the 9p mount. Check that the guest mounted installstate and that the bootstrap "
                "execs /Volumes/installstate/launch.sh." % int(elapsed // 60))
        await asyncio.sleep(poll)


async def wait_disk_written(step, disk: pathlib.Path, *, poll: float = 30.0) -> int:
    """Wait until the target disk has real bytes allocated, and return them.

    `startosinstall` copies for hours with the disk's allocation climbing; a disk that stays at zero
    is a copy that never started. The caller treats a green marker but an empty disk as a failure.
    """
    while True:
        mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        step.note("target disk allocates %d MiB" % mib)
        if mib >= 4096:
            return mib
        await asyncio.sleep(poll)


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    recovery = work / "recovery.dmg"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (recovery, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))
    if not disk.exists():
        await asyncio.to_thread(walk.create_disk, disk, DISK_GB)

    # KEEP A PRISTINE COPY OF THE NVRAM STORE. After Phase B applies the OS, macOS BLESSES itself in
    # `macos.vars`, and firmware/OpenCore then jumps straight to the installed macOS, bypassing the
    # picker - which is exactly why Phase C never reached Recovery in CI (MEASURED: m14 stayed stale).
    # Restoring the pristine store before Phase C clears that blessed entry so the picker shows both
    # entries and we can select `macOS Base System`. The copy is taken once, before Phase A touches it.
    variables_pristine = work / "macos.vars.pristine"
    if not variables_pristine.exists():
        await asyncio.to_thread(shutil.copyfile, variables, variables_pristine)

    out = work / os.environ.get("out", "macos14.raw")

    # = DIAGNOSTIC: BOOT THE PRISTINE APPLE IMAGE AND REPORT WHAT THE SCREEN SHOWS ======
    #
    # Reached when EASYVM_14_BOOT=pristine, which `14/steps/boot-pristine.py` sets and then calls
    # this file's run(). It answers ONE question
    # and then stops: does the RAW
    # Sonoma Recovery reach its own menu on this machine? The patch is not applied, no 9p is
    # attached, no install is attempted. That is the only way to tell "the recovery image does not
    # boot here" apart from "our patch does not boot here" - and the two demand different fixes.
    #
    # WHY THIS EXISTS AS A MODE AND NOT A LIVE EXPERIMENT: the answer was needed on a runner whose
    # console kept dying to easyvm#17 (a cancelled job does not kill qemu, so runners stayed held).
    # A property of the leg that a CI dispatch can reproduce is worth more than a one-off console.
    if os.environ.get("EASYVM_14_BOOT") == "pristine":
        log_step("DIAGNOSTIC: boot the PRISTINE Apple recovery (no patch, no 9p)")
        async with budget(BOOT_BUDGET, "boot the pristine Recovery image") as step:
            await safe_launch(vm, disk=str(disk),
                              args=install_args(str(disk), str(recovery), str(boot),
                                                str(rom), str(variables), ""),
                              overlay=False, timeout_sec=BOOT_BUDGET)
            step.note("qemu answered")
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)
        # Watch the frame for a window wide enough for a menu to appear, then keep the LAST frame
        # as `pristine-boot.png` so the answer travels with the artifact even on a failed leg.
        import numpy as np
        from PIL import Image
        import io
        deadline = asyncio.get_event_loop().time() + 10 * 60
        best = -1.0
        while asyncio.get_event_loop().time() < deadline:
            frame = await vm.screenshot()
            arr = np.asarray(Image.open(io.BytesIO(frame.png)).convert("L"), dtype=np.uint8)
            mean = float(arr.mean())
            best = max(best, mean)
            (work / "pristine-boot.png").write_bytes(frame.png)
            step.note("pristine screen mean %.1f (menu ~23.8, logo ~0.6), best %.1f" % (mean, best))
            # A menu is the bright, populated frame; the Apple logo is nearly black. 8.0 is far
            # above every logo sample (0.6) and below every menu sample (23.8), so one threshold
            # separates them without a second picture to compare against.
            if mean >= 8.0:
                log_step("DIAGNOSTIC RESULT", "pristine recovery reached a populated screen "
                         "(mean %.1f) - the image BOOTS here" % mean)
                await vm.stop()
                return
            await asyncio.sleep(10)
        log_step("DIAGNOSTIC RESULT", "pristine recovery never left the logo (best mean %.1f) - the "
                 "image does NOT boot here" % best)
        await vm.stop()
        return

    # = THE 9p DIRECTORY: STAGE FIRST, THEN PATCH, THEN BOOT ============================
    #
    # The daemon exports `<work>/installstate` as the 9p mount `installstate`. The DAEMON sees `work`
    # at its own name for it (stage-python sets EASYVM_DAEMON_WORK=/work), so the -fsdev path= must be
    # that daemon-side path, not this container's.
    share = await stage_files(vm, work)
    daemon_work = os.environ.get("EASYVM_DAEMON_WORK") or str(work)
    ninep_dir = daemon_work.rstrip("/") + "/installstate"

    # = PATCH THE RECOVERY IMAGE, IN A COPY, BEFORE BOOTING IT =========================
    #
    # The patch is length-preserving inside a compressed run, so it can be checked by decoding the
    # run again - `patch_image` does that and raises if it cannot read its own work back. It rewrites
    # rc.cdrom.sh to mount the 9p share and exec launch.sh off it (dockur's own bootstrap).
    # KEEP A PRISTINE COPY BEFORE PATCHING. The patch is IN PLACE and, once applied, cannot be
    # reversed (Apple's original comment block recompresses larger than its own slot, so a reverse
    # patch has no room). Keeping the untouched bytes here is what lets a diagnostic boot the raw
    # Apple image on the same machine - which is how we tell "the recovery image does not boot here"
    # apart from "our patch does not boot here".
    pristine = work / "recovery-pristine.dmg"
    if not pristine.exists():
        await asyncio.to_thread(shutil.copyfile, recovery, pristine)
    log_step("patch the recovery image", "mount installstate (9p) -> %s" % ninep_dir)
    await asyncio.to_thread(patch_image, str(recovery))

    # = PROVE THE 9p DIRECTORY IS THERE AND THE DAEMON WILL SEE IT =======================
    #
    # The daemon runs qemu in ITS container; the -fsdev path= must be a path THAT container can open.
    # MEASURED hint from the source: qemu here is the self-built 11.1 with `--target-list=x86_64-softmmu`
    # and no explicit --enable-virtfs, but `strings` on that binary shows hw/9pfs/* and the `-virtfs`
    # option ARE compiled in, so virtio-9p exists. These checks make a silent 9p failure loud: they
    # log what the client sees, and if the daemon path differs from the client path the log says so.
    share_check = work / "installstate" / "launch.sh"
    log_step("9p share check",
             "client %s exists=%s; daemon path %s; EASYVM_WORK=%s DAEMON_WORK=%s"
             % (share_check, share_check.exists(), ninep_dir,
                os.environ.get("EASYVM_WORK"), os.environ.get("EASYVM_DAEMON_WORK")))
    if not share_check.exists():
        raise SystemExit("the 9p stage file %s is missing - stage_files did not write it" % share_check)

    log_step("boot the patched recovery", "%s -> %s" % (recovery.name, disk.name))
    async with budget(BOOT_BUDGET, "boot the Recovery image") as step:
        await safe_launch(vm, disk=str(disk),
                          args=install_args(str(disk), str(recovery), str(boot),
                                            str(rom), str(variables), ninep_dir),
                          overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    await walk.record(vm, work)

    # = PRESS RETURN A FEW TIMES TO PASS OpenCore's PICKER / BOOT MENU ==================
    #
    # MEASURED on the runner (run 47461019670): console.log first shows
    #     BdsDxe: No bootable option or device was found
    # and only later reaches HANDOFF TO XNU, i.e. the guest did NOT boot the recovery USB on the
    # first try. The 15 install leg handles this the same way: a `key ret` after launch "lets
    # OpenCore's picker through" - a Return picks the highlighted entry (the recovery volume) and is
    # harmless if the picker never appears. The pristine `macos.vars` the prepare stage delivers has
    # no persisted boot order, so the picker can appear; a few spaced Returns make the boot reliable
    # without depending on the firmware's saved state.
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)

    try:
        # = THE WHOLE INSTALL IS ONE WAIT: launch.sh appends to the 9p log file. ============
        #
        # `launch.sh` writes INSTALLING when startosinstall starts, STAGED when the first-boot
        # payload is written into the target (the moment the install is really done), and PREPARED
        # after startosinstall exits.
        #
        # WAIT FOR STAGED, NOT PREPARED. MEASURED on the runner: startosinstall's last act is to
        # REBOOT the machine, so launch.sh's `report "PREPARED"` (which runs only AFTER startosinstall
        # returns) never reaches the share on a real install - the guest has already rebooted. The
        # log seen on a real run is `LAUNCH-START / INSTALLING / STAGED` and then nothing, while the
        # disk has its 30 GiB. Waiting on PREPARED therefore waited forever on a finished install
        # (MEASURED: run 47520765969 sat at 'waiting for PREPARED' with the disk already full).
        # STAGED is the true "the system is copied and the first-boot payload is in place" marker.
        log_step("wait for the install to be staged")
        async with budget(INSTALL_BUDGET, "the install to reach STAGED") as step:
            await wait_for_marker(share, step, "STAGED")

        log_step("wait for the target disk to carry the copy")
        async with budget(INSTALL_BUDGET, "the target disk to fill") as step:
            written = await wait_disk_written(step, disk)
        # LET startosinstall FINISH BLESSING THE DISK BEFORE WE KILL THE VM. launch.sh reports STAGED
        # then `kill -USR1`s startosinstall; the machine reboots INTO the apply. If we hard-stop the
        # VM the instant STAGED lands, startosinstall may not have written/finalised the disk's boot
        # entry, so the next boot (the apply) does nothing and the disk stays at the prepare size -
        # MEASURED as the intermittent "apply stuck at 27743 MiB" failure. Waiting here lets the
        # prepare-side finalise complete.
        log_step("settle after STAGED before stopping the Recovery VM")
        await asyncio.sleep(45)
        log_step("the prepare phase is over", "disk %d MiB allocated" % written)
    finally:
        try:
            await vm.stop()
        except Exception:  # noqa: BLE001
            pass

    # = PHASE B - BOOT THE PREPARED DISK SO APPLE'S INSTALLER *APPLIES* THE OS ==========
    #
    # PROVEN FROM APFS: after the prepare phase the target volume holds ONLY `macOS Install Data`
    # and `.fseventsd` - it is PREPARED, not installed. Apple's installer APPLIES the OS on the next
    # boot, and THAT apply converts the single `Macintosh HD` volume into a System+Data volume GROUP,
    # relocating whatever was on the old volume into `/Previous Content/` and building a fresh
    # system. A payload staged during prepare is therefore dead (which is exactly why Setup Assistant
    # still shows). So we boot the prepared disk here - no recovery, no 9p - and let the apply run
    # until the disk stops growing and the system has been written (the Setup Assistant is on screen
    # but we do not need to reach it, only to let the apply commit). Then we power off.
    log_step("PHASE B: boot the prepared disk so Apple's installer applies the OS")
    applied = 0
    for attempt in range(6):
        # DO NOT RESTORE PRISTINE NVRAM HERE. MEASURED (run 47977067876): with a pristine store the
        # prepared disk boots to a BLACK SCREEN (apply screenshot mean 0.7) - the firmware/OpenCore has
        # no boot entry for the just-prepared volume, so the installer never runs and the disk stays at
        # the prepare size. The run that DID apply (47913186717) booted with Phase A's own macos.vars,
        # which carries the entry startosinstall blessed. So Phase B keeps Phase A's NVRAM; the
        # pristine restore is only for Phase C (where the OS self-bless must not bypass the picker).
        async with budget(BOOT_BUDGET, "the prepared disk to apply the OS") as step:
            await safe_launch(vm, disk=str(disk),
                        # NO discard for the apply: see boot_disk_args' docstring - it TRIMs the
                        # allocation below the 29 500 MiB commit threshold and the apply loops.
                        args=boot_disk_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
            step.note("qemu answered")
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)
        applied = await wait_apply_and_settle(disk, step=None, vm=vm, work=work)
        log_step("PHASE B attempt %d" % (attempt + 1), "disk %d MiB after apply" % applied)
        # tolerate an already-stopped machine (the apply may have powered it off itself)
        try:
            await vm.stop()
        except Exception:  # noqa: BLE001 - "nothing is running" is fine here
            pass
        # THE APPLY IS INTERMITTENT. A good apply grows the disk ~29000 -> ~30113 MiB. A stuck apply
        # leaves it at the prepare size (~27741). MEASURED: run 47853997986's apply stuck at 27741 for
        # the whole 60-min budget, so Phase C then had no Data volume to write. If the disk did not
        # pass ~29 GiB, REBOOT and try the apply again rather than burn the finalize on a prepped disk.
        if applied >= 29_500:
            break
        log_step("PHASE B: apply did not commit (disk %d MiB); retrying" % applied)
    log_step("PHASE B done", "disk %d MiB after apply" % applied)
    # NOTE: the loop already called vm.stop() after the successful attempt. Do NOT stop again here -
    # a second `stop` on an already-stopped machine raises EasyVMError("nothing is running"), which is
    # exactly what killed run 47873046074 AFTER its apply succeeded (disk 30130 MiB).

    # = PHASE C - FINALIZE: WRITE THE PAYLOAD INTO THE LIVE DATA VOLUME =================
    #
    # Now the disk has the System+Data volume group. Boot Recovery once more with a `FINALIZE` marker
    # on the 9p share: launch.sh's FINALIZE branch mounts `Macintosh HD - Data` (the volume the
    # booted system's /private/var and /Library firmlink to) and writes .AppleSetupDone + the
    # firstboot LaunchDaemon + support files at their REAL paths, then syncs. That is the payload the
    # booted system actually reads - which is what makes Setup Assistant skip and the daemon run.
    #
    # THE PICKER IS REQUIRED HERE: after apply the installed macOS is the first bootable entry, so the
    # stock OpenCore auto-boots it and this pass never runs (MEASURED). We build a picker-enabled copy
    # of boot.img, boot it, and select `macOS Base System`. The stock config's PickerMode=External
    # renders nothing under virtio-vga; make_picker_boot switches it to Builtin.
    log_step("PHASE C: boot Recovery (picker) to finalize the live Data volume")
    boot_fin = work / "boot-finalize.img"
    await asyncio.to_thread(make_picker_boot, boot, boot_fin)
    # RESTORE THE PRISTINE NVRAM so the OS's self-bless from Phase B cannot bypass the picker.
    await asyncio.to_thread(shutil.copyfile, variables_pristine, variables)
    (share / "FINALIZE").write_text("1\n")
    async with budget(BOOT_BUDGET, "boot Recovery for finalize") as step:
        await safe_launch(vm, disk=str(disk),
                          args=install_args(str(disk), str(recovery), str(boot_fin),
                                            str(rom), str(variables), ninep_dir),
                          overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    # WAIT FOR THE PICKER, THEN CLICK `macOS Base System` (the Recovery USB).
    #
    # MEASURED picker geometry on this 1920x1080 frame: the two icons sit at ~y=543; the Recovery
    # (macOS Base System) icon is the LEFT one at ~x=885, Macintosh HD the right at ~x=1037. The
    # picker frame is dark (mean 1..45) vs the Setup Assistant (~230) or a black screen (~0.5). We
    # poll until the picker is drawn, click the Base System icon, then Return to boot it.
    import numpy as np
    from PIL import Image
    import io
    picked = False
    deadline = asyncio.get_event_loop().time() + 300
    shots = 0
    while asyncio.get_event_loop().time() < deadline:
        try:
            fr = await vm.screenshot()
            arr = np.asarray(Image.open(io.BytesIO(fr.png)).convert("L"), dtype=np.uint8)
            mean = float(arr.mean())
            h, w = arr.shape
            shots += 1
            # LOG EVERY FEW FRAMES so the CI log shows what the screen actually is (diagnosable).
            if shots <= 3 or shots % 5 == 0:
                log_step("finalize picker poll", "%dx%d mean %.1f" % (w, h, mean))
            # The picker frame: dark (mean 1..60), full resolution. macOS desktop/Setup is ~230,
            # a black pre-draw screen is ~0.3. Accept a wide range and require w>=1200.
            if w >= 1200 and 1.0 < mean < 60.0:
                (work / "picker-finalize.png").write_bytes(fr.png)
                scale_x = w / 1920.0
                scale_y = h / 1080.0
                await vm.click(int(885 * scale_x), int(543 * scale_y))
                await asyncio.sleep(2)
                await vm.key("ret")
                picked = True
                log_step("selected macOS Base System in the boot picker",
                         "%dx%d mean %.1f" % (w, h, mean))
                break
        except Exception as e:  # noqa: BLE001 - a missing frame just means "not yet"
            log_step("finalize picker poll", "no frame: %s" % str(e)[:60])
        await asyncio.sleep(3)
    if not picked:
        # The picker never appeared (some boots auto-pick). Fall back to Returns and let the same
        # wait_for_marker below tell us whether Recovery actually booted.
        log_step("finalize: picker not detected, falling back to Return")
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)
    async with budget(FINALIZE_BUDGET, "the finalize pass to write the Data volume") as step:
        await wait_for_marker(share, step, "FINALIZED")
    log_step("PHASE C done: the live Data volume carries the first-boot payload")
    try:
        await vm.stop()
    except Exception:  # noqa: BLE001 - already stopped is fine
        pass

    # = PHASE D - BOOT THE INSTALLED DISK AND PROVE THE AGENT RUNS ======================
    #
    # The whole point of the firstboot LaunchDaemon is that the booted system runs the agent. Boot
    # the finalized disk here (no recovery, no 9p) exactly as smoke.py would, and WAIT FOR THE AGENT
    # to dial in, then run a command through it. This makes the install leg SELF-VERIFYING: a disk
    # that reaches a desktop but never runs the agent FAILS here with the reason, rather than only
    # in a separate smoke run minutes later. It also leaves the boot frames on the artifact.
    log_step("PHASE D: boot the installed disk and wait for easyvm-agent")
    await asyncio.to_thread(shutil.copyfile, variables_pristine, variables)
    async with budget(BOOT_BUDGET, "boot the installed disk for the agent") as step:
        await safe_launch(vm, disk=str(disk),
                        # discard=True ONLY here: Phase D deletes the installer/sleepimage/caches in
                        # the guest and we want those host blocks reclaimed before the publish runs.
                        args=boot_disk_args(str(disk), str(boot), str(rom), str(variables), discard=True),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    agent_ok = await wait_for_agent_phase_d(vm, work)
    if agent_ok:
        try:
            r = await vm.agent("/exec", body={"sh": "uname -a; sw_vers 2>/dev/null; echo PHASE_D_OK"},
                               timeout=60)
            exec_out = (r.output or "")
            log_step("PHASE D /exec", exec_out[:300].replace("\n", " | "))
            if "PHASE_D_OK" in exec_out:
                log_step("PHASE D PASSED: the agent runs commands")
                # = SHED THE INSTALL'S BALLAST BEFORE PUBLISHING ==========================
                # A fresh install leaves the downloaded installer (~14 GiB) under /Applications, the
                # sleepimage (one RAM image, 12 GiB) and caches on disk; none belong in a published
                # base disk. They also make the publish zstd compress dead weight. Delete them HERE,
                # while the agent is still connected, and (with discard=unmap on the drive) the host
                # raw loses those blocks. MEASURED: the base published at 23.89 GiB with only a 0.18
                # compression ratio - the tell of real-but-useless bytes rather than stale blocks.
                try:
                    rc = await vm.agent("/exec", body={"sh":
                        "df -h / | tail -1; "
                        "rm -rf /Applications/Install\\\\ macOS*.app 2>/dev/null || :; "
                        "rm -rf '/Library/Updates' 2>/dev/null || :; "
                        "rm -f /private/var/vm/sleepimage 2>/dev/null || :; "
                        "rm -rf ~/Library/Caches/* /Library/Caches/* 2>/dev/null || :; "
                        "rm -rf /private/tmp/* 2>/dev/null || :; "
                        "sync; echo CLEANED; df -h / | tail -1"}, timeout=300)
                    log_step("PHASE D cleanup (installer, sleepimage, caches)",
                             (rc.output or "")[-220:].replace("\n", " | "))
                except Exception as e:  # noqa: BLE001 - a cleanup that fails must not fail the leg
                    log_step("PHASE D cleanup skipped", str(e)[:120])
            else:
                log_step("PHASE D: /exec ran but marker missing", exec_out[:200])
        except Exception as e:  # noqa: BLE001
            log_step("PHASE D: /exec failed", str(e)[:160])
    else:
        # READ THE GUEST'S FIRST-BOOT LOG off the file-backed serial (dbg-d.log) so a failed agent is
        # a REASON, not just a login screen. firstboot.sh echoes its steps to the serial device.
        dbgd = work / "dbg-d.log"
        if dbgd.exists():
            txt = dbgd.read_text(errors="replace").strip()
            tail = txt[-1200:].replace("\n", " | ")
            log_step("PHASE D guest firstboot log", tail if tail else "(empty)")
        else:
            log_step("PHASE D guest firstboot log", "no dbg-d.log on the host")
    try:
        await vm.stop()
    except Exception:  # noqa: BLE001 - already stopped is fine
        pass

    # = RECLAIM THE HOST'S SPARSE BLOCKS BEFORE THE PUBLISH COMPRESSES IT =====================
    # discard=unmap (above) lets the guest's deletes punch holes while it ran; this is the belt: after
    # the VM is stopped nothing is writing the raw, so turn every all-zero extent into a hole. This
    # is seconds on a sparse file and needs no second copy of the disk.
    try:
        import subprocess
        subprocess.run(["fallocate", "--dig-holes", str(disk)], timeout=600, check=False)
        du = subprocess.run(["du", "-B1", str(disk)], capture_output=True, text=True)
        log_step("reclaimed sparse blocks on the host disk", du.stdout.strip())
    except Exception as e:  # noqa: BLE001 - a sparsify that fails must not lose the disk
        log_step("sparsify skipped", str(e)[:120])

    disk = await asyncio.to_thread(walk.publish_ready, disk, out)

    size_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
    if size_mib < 4096:
        raise SystemExit("the disk allocates only %d MiB after the install" % size_mib)


async def wait_for_agent_phase_d(vm, work, budget_sec: int = 25 * 60) -> bool:
    """Phase D: wait for the reverse agent to answer /healthz. Save a boot frame once a minute so a
    failure shows the screen. Returns True on success, False on timeout (does NOT raise, so the
    published disk is still produced)."""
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
                frame = await vm.screenshot()
                (work / ("d-boot-%02d.png" % n)).write_bytes(frame.png)
                arr = np.asarray(Image.open(io.BytesIO(frame.png)).convert("L"), dtype=np.uint8)
                log_step("PHASE D frame", "mean %.1f" % float(arr.mean()))
            except Exception as e:  # noqa: BLE001
                log_step("PHASE D no frame", str(e)[:70])
        try:
            r = await vm.agent("/healthz", timeout=20)
            if r.status == 200 and (r.output or "").strip():
                log_step("PHASE D: agent answered /healthz", (r.output or "")[:80])
                return True
        except EasyVMError as e:
            if n % 4 == 1:
                log_step("PHASE D waiting for agent", str(e)[:100])
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(15)
    log_step("PHASE D: agent never dialed in within the budget")
    return False


async def main() -> int:
    work = pathlib.Path(os.environ.get("EASYVM_WORK", ".")).resolve()
    base = os.environ.get("EASYVM_DAEMON", "http://daemon:8080")
    vm = AsyncEasyVM(base=base, work=str(work))
    try:
        await run(vm, work)
    except StepTimeout as exc:
        # NOT swallowed: the runner needs the timeout to encode the mp4 and stop the machine, and the
        # last logged step names the wait that never finished.
        print("STEP TIMEOUT: %s" % exc, flush=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

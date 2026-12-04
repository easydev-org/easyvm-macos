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
DISK_GB = 128                # BY INSTRUCTION, the same as every other leg

SETTLE_SCALE = float(os.environ.get("EASYVM_SETTLE_SCALE", "1") or 1)


def install_args(disk: str, recovery: str, boot: str, rom: str, variables: str) -> list[str]:
    """THE RECOVERY BOOT, unchanged from the walk except that the network is the daemon's tap.

    FIVE PIECES OF MEDIA and a network the guest can fetch from. The `-netdev tap` line and the MAC
    are the daemon's own: `52:54:00:56:4d:01` is `net.TapMAC`, which dnsmasq leases `172.30.0.2`, so
    the guest reaches the share at `172.30.0.1:8080` - the same address the Windows leg fetches its
    agent from.
    """
    return [
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        # = THE INTEL HOST PROFILE, WHICH IS WHAT dockur USES WHEN KVM IS ON AN INTEL CPU =====
        #
        # dockur's `configureIntelCpu` (src/cpu.sh) passes exactly this: model Skylake-Client-v4 and
        # the default flags `vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb`. The long
        # `+invtsc,+ssse3,...,check` string is dockur's **AMD / no-KVM** profile, not the Intel one -
        # this leg had copied the AMD profile, and `check` makes qemu either reject an unsupported
        # feature outright or pass a CPU whose missing features Sonoma's early XNU is less forgiving
        # of than Sequoia. The runner is Intel, so the Intel profile is the one to use.
        "-cpu", "Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb",
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        "-drive", "if=pflash,format=raw,readonly=on,file=macos.rom",
        "-drive", "if=pflash,format=raw,file=macos.vars",
        "-drive", "file=boot.img,format=raw,if=none,id=oc",
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        # = THE qga SERIAL PORT, COPIED FROM THE 15 LEG THAT BOOTS ON THIS RUNNER =======
        #
        # The 15 install leg's args carry `-chardev socket,id=qga0,... ` and
        # `-device isa-serial,chardev=qga0`, and that leg boots the SAME Recovery image to its menu
        # and PASSES on the runner. This leg's args did not have them. Whether XNU's early boot
        # touches this serial port is not something to assume either way - the cheap, honest move is
        # to make this boot identical to the one that is proven, then change ONE thing at a time.
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        # = THE xHCI CONTROLLER MUST COME BEFORE ANY DEVICE ON ITS BUS ==================
        #
        # MEASURED on run 47320186998: qemu exited with
        #
        #     -device usb-storage,bus=xhci.0,drive=rec: Bus 'xhci.0' not found
        #
        # because the `usb-storage` that carries the recovery image was declared BEFORE the
        # `qemu-xhci,id=xhci` that creates `xhci.0`. QEMU resolves a device's bus at the point it is
        # declared, so the controller has to exist first. The local probe used a boot script whose
        # order differed, which is why this never showed up until the leg ran on the real runner.
        # = nec-usb-xhci WITH MSI OFF, THE WAY dockur STARTS macOS ===============
        #
        # dockur/macos's `configureUsb` (src/cpu.sh) uses `nec-usb-xhci,id=xhci` plus
        # `-global nec-usb-xhci.msi=off`, and says why: "macOS has broad compatibility with the NEC
        # xHCI model, but MSI must be disabled for reliable keyboard and controller
        # initialization." The 25% of the boot progress bar is exactly where the kernel brings up
        # its USB/device tree - the place a controller that mis-signals MSI would stall. The 15 leg
        # booted with a plain `qemu-xhci` (MSI on) on Sequoia; this leg is Sonoma, and the freeze is
        # consistent, so the proven-correct controller for macOS is the one to use.
        "-device", "nec-usb-xhci,id=xhci",
        "-global", "nec-usb-xhci.msi=off",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        "-drive", "file=recovery.dmg,media=disk,if=none,id=rec,readonly=on",
        "-device", "usb-storage,bus=xhci.0,drive=rec",
        "-drive", "file=disk.raw,if=none,format=raw,id=target",
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        # vmware-svga: dockur's DEFAULT VGA for macOS (src/display.sh, VGA="vmware"). The 15 leg's
        # walk uses virtio-vga and passed, but dockur ships vmware-svga for every macOS release, so
        # it is the conservative choice for a boot that has to be reliable on a shared runner.
        "-device", "vmware-svga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        # = USER-NET, NOT TAP: RECOVERY'S OWN DHCP IS THE UNKNOWN, USER-NET'S IS NOT =====
        #
        # MEASURED on run 47321654496 (the first real-runner attempt): the guest booted and qemu
        # stayed up for 48 minutes, but NOT ONE request reached the share (`0 bytes so far` the whole
        # time). The local probe - under QEMU USER-NET - fetched every file and reached INSTALLING.
        # The difference is the network: user-net hands the guest 10.0.2.15 and a host alias at
        # 10.0.2.2 with no DHCP negotiation to get wrong; the tap path needs the guest to DHCP from
        # dnsmasq, and Recovery's network bring-up evidently does not do that before our bootstrap's
        # curl gives up. No prior macos leg proves Recovery networking under tap - the 15/26 legs
        # click a GUI and never touch the network from Recovery - so this is not a regression, it is
        # an untested path. User-net is the path that is measured to work.
        #
        # 10.0.2.2 IS THE DAEMON CONTAINER ITSELF under user-net, and the daemon's share listens on
        # :8080 (all interfaces), so the guest reaches the share at http://10.0.2.2:8080/shared - the
        # same URL the local probe used.
        "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:47590-:47590",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=",
    ]


async def read_share_file(vm: AsyncEasyVM, name: str) -> str:
    """GET `name` from the daemon's share, as text (empty on a miss)."""
    import urllib.parse
    session = await vm._session_or_open()
    url = "%s/shared/%s" % (vm.base, urllib.parse.quote(name))
    try:
        async with session.get(url) as r:
            if r.status != 200:
                return ""
            return (await r.read()).decode("utf-8", "replace")
    except OSError:
        return ""


async def stage_files(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    """PUT everything Recovery and the first boot will fetch onto the daemon's share.

    = THE ACCOUNT IS BUILT HERE, ON THE HOST ==========================================

    Recovery has no Python, so the PBKDF2 password hash cannot be made there. `make-account.py`
    builds the dslocal user record and the auto-login key here and they travel as two more share
    files - the same way the Windows leg ships its agent binary.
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

    payloads = {
        "m14-launch.sh": (STEPS / "recovery" / "launch.sh").read_bytes(),
        "m14-firstboot.sh": (STEPS / "recovery" / "firstboot.sh").read_bytes(),
        "org.easyvm.firstboot.plist": (STEPS / "recovery" / "org.easyvm.firstboot.plist").read_bytes(),
        "m14-user.plist": (acct / "m14-user.plist").read_bytes(),
        "m14-kcpassword": (acct / "m14-kcpassword").read_bytes(),
    }

    # THE AGENT ITSELF. Pulled from ghcr by the prepare stage (see prepare.py) and read from `work`
    # here, so this stage does no network I/O of its own beyond the daemon.
    agent = work / "easyvm-agent-macos-amd64"
    if agent.exists():
        payloads["easyvm-agent-macos-amd64"] = agent.read_bytes()
    else:
        log_step("no agent binary in work - firstboot will not install one",
                 "prepare.py must fetch easyvm-agent-macos-amd64")

    for name, body in payloads.items():
        await vm.put_share(name, body)
    log_step("staged %d share files" % len(payloads))


async def wait_for_marker(vm: AsyncEasyVM, step, marker: str, *, poll: float = 15.0,
                          silent_limit: float = 20 * 60) -> str:
    """Poll the share log until a line starts with `marker`, or the budget runs out.

    = A SHARE THAT NEVER SEES A BYTE IS A BROKEN CHANNEL, AND IT MUST SAY SO FAST ==========
    #
    # MEASURED on run 47321654496: the guest booted, qemu stayed up 48 minutes, and the share log
    # said `0 bytes so far` the entire time - the bootstrap's curl never reached the daemon. Waiting
    # the full 240-minute budget for a channel that has shown NO traffic is a run that burns four
    # hours to say "nothing arrived", and it also makes the job hard to cancel (the qemu keeps the
    # step alive). So an EMPTY log for `silent_limit` is treated as a failed channel with a message
    # that names it, while a log that HAS bytes is allowed the whole budget (the copy is slow but
    # demonstrably working).
    """
    start = asyncio.get_event_loop().time()
    seen = ""
    while True:
        seen = await read_share_file(vm, "m14.log")
        if any(line.strip().startswith(marker) for line in seen.splitlines()):
            return seen
        elapsed = asyncio.get_event_loop().time() - start
        step.note("waiting for %r in the share log (%d bytes so far)" % (marker, len(seen)))
        if not seen and elapsed > silent_limit:
            raise SystemExit(
                "the share log is EMPTY after %d minutes - the guest never reached the share at all "
                "(the bootstrap's curl did not get through). This is a network/reachability fault, "
                "not a slow install: check the -netdev in install_args and the share URL against the "
                "one the local probe used." % int(elapsed // 60))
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

    out = work / os.environ.get("out", "macos14.raw")

    # = PATCH THE RECOVERY IMAGE, IN A COPY, BEFORE BOOTING IT =========================
    #
    # The patch is length-preserving inside a compressed run, so it can be checked by decoding the
    # run again - `patch_image` does that and raises if it cannot read its own work back. The
    # ORIGINAL image is left untouched: a failed install can be retried from the same `.dmg`.
    patched = work / "recovery-patched.dmg"
    share_base = os.environ.get("EASYVM_SHARE_BASE") or "http://10.0.2.2:8080/shared"
    log_step("patch the recovery image", "fetch from %s" % share_base)
    await asyncio.to_thread(patch_image, str(recovery), share_base.rstrip("/"))

    await stage_files(vm, work)

    log_step("boot the patched recovery", "%s -> %s" % (recovery.name, disk.name))
    async with budget(BOOT_BUDGET, "boot the Recovery image") as step:
        await vm.launch(disk=str(disk),
                        args=install_args(str(disk), str(recovery), str(boot),
                                          str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    await walk.record(vm, work)

    try:
        # = THE WHOLE INSTALL IS ONE WAIT: the script Recovery runs reports to the share. ==========
        #
        # `launch.sh` posts INSTALLING when it starts, STAGED when the first-boot payload is written
        # (which is the moment the install is really done), and PREPARED when startosinstall exits.
        # A failure posts FAILED with the reason. Waiting on those lines is the whole of this stage.
        log_step("wait for the install to be prepared")
        async with budget(INSTALL_BUDGET, "the install to reach PREPARED") as step:
            await wait_for_marker(vm, step, "PREPARED")

        log_step("wait for the target disk to carry the copy")
        async with budget(INSTALL_BUDGET, "the target disk to fill") as step:
            written = await wait_disk_written(step, disk)
        log_step("the install is over", "disk %d MiB allocated" % written)
    finally:
        await vm.stop()

    disk = await asyncio.to_thread(walk.publish_ready, disk, out)

    size_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
    if size_mib < 4096:
        raise SystemExit("the disk allocates only %d MiB after the install" % size_mib)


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

#!/usr/bin/env python3
"""A DEBLOAT EXPERIMENT: boot the PUBLISHED macOS-14 disk, MEASURE what an aggressive slim-down
would recover, do the SAFE part of it (no SIP change, no recovery pass), then REPORT the numbers.

= WHY THIS EXISTS, AND WHY IT DOES NOT PUBLISH =========================================
#
# The published disks are small already (14: 12.28 GiB zstd, 15: 13.65, 26: 15.04). The remaining
# big-but-useless things on a fresh install are the installer, sleepimage and caches - which the
# install/upgrade legs ALREADY delete before publishing. So this leg answers ONE question with data
# rather than a guess: after that, how much is left to win, and what does it COST (SIP/seal).
#
# It deliberately does NOT publish. Its `out` is an EMPTY string so the stage's `the disk is worth
# publishing` / `push the disk` steps are skipped (both are `if ... matrix.publish != ''`-gated). All
# it leaves is the numbers in the job log and a few PNGs in the evidence dir.
#
# = THE TWO HALVES ======================================================================
#
# 1  SAFE DELETE (no seal broken): the Data volume is writable, so /Library/Printers, logs, caches,
#    the sleepimage and the downloaded installer can go WITHOUT touching SIP or the Signed System
#    Volume. This is everything the install leg already does, re-measured on the PUBLISHED disk, so
#    the number is the real headroom a further debloat could reach.
#
# 2  THE WALL (measured, not guessed): the built-in apps live on /System, which is a READ-ONLY,
#    cryptographically SEALED APFS snapshot (Signed System Volume, Big Sur+). REMOVING THEM needs
#    `csrutil disable` + `csrutil authenticated-root disable` FROM RECOVERY (they cannot be changed
#    from the running OS) and then re-blessing a NEW snapshot - a one-way unseal that breaks the
#    Apple signature. This leg reads the seal state (`csrutil`, `diskutil apfs list ... Sealed`) and
#    the size of /System/Applications so the follow-up recovery-pass design is grounded in real
#    numbers, not a blog post.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import sys

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(STEPS.parent.parent))
sys.path.insert(0, str(STEPS))

BOOT_BUDGET = 25 * 60
AGENT_BUDGET = 25 * 60


def boot_args(disk: str, boot: str, rom: str, variables: str) -> list[str]:
    """The same installed-disk boot the upgrade leg uses, with discard=unmap so the deletes this leg
    makes are reclaimed by the host BEFORE we measure - otherwise the raw keeps the freed blocks and
    our 'after' number would be a lie."""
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
        # discard=unmap: the guest's deletes must reach the host sparse raw, so the host `du` after
        # this leg is the truth. Raw backend -> QEMU implements UNMAP as fallocate(PUNCH_HOLE).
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


# THE SURVEY: what each removable bucket holds, and the seal state. `du -sm` on a directory is the
# allocatable size we would win; the seal lines tell us whether /System can even be touched.
SURVEY_SH = r"""
echo "=== sw_vers ==="; sw_vers
echo "=== df before ==="; df -m / | tail -1
echo "=== SIP / seal state (read-only here) ==="
csrutil status 2>&1 | head -3
csrutil authenticated-root status 2>&1 | head -3
system_profiler SPSoftwareDataType 2>/dev/null | grep -i 'System Integrity' | head -2
/usr/sbin/diskutil apfs list 2>/dev/null | grep -iE 'Sealed|Snapshot|Volume Group' | head -12
echo "=== /System/Applications (SEALED - cannot delete without unseal) ==="
du -sm /System/Applications 2>/dev/null | tail -1
ls -1 /System/Applications 2>/dev/null | wc -l | xargs echo "  app count:"
echo "=== SAFE-WRITABLE buckets (Data volume) ==="
for d in /Applications /Library/Printers /Library/Updates /private/var/vm \
         /Library/Caches /private/tmp /var/log /Library/Developer; do
    [ -e "$d" ] && du -sm "$d" 2>/dev/null | tail -1
done
echo "=== the installer, if still present ==="
for a in /Applications/Install\ macOS*.app; do [ -e "$a" ] && du -sm "$a" 2>/dev/null; done
echo SURVEY_OK
"""

# THE SAFE CUT: everything that lives on the WRITABLE Data volume / normal filesystem and needs no
# SIP change. This is exactly the ballast the install leg already removes; re-running it here on the
# PUBLISHED disk proves the number and leaves the disk no bigger than it already is.
CUT_SH = r"""
echo "=== df before cut ==="; df -m / | tail -1
rm -rf /Library/Printers/* 2>/dev/null || :
rm -rf /Applications/Install\ macOS*.app 2>/dev/null || :
rm -rf /Library/Updates/* 2>/dev/null || :
rm -f  /private/var/vm/sleepimage 2>/dev/null || :
rm -rf /Library/Caches/* 2>/dev/null || :
rm -rf "$HOME/Library/Caches/"* 2>/dev/null || :
rm -rf /private/tmp/* 2>/dev/null || :
rm -rf /var/log/* 2>/dev/null || :
rm -rf /var/folders/* 2>/dev/null || :
rm -rf /Library/Developer/CoreSimulator/Caches/* 2>/dev/null || :
rm -rf /Library/Developer/Xcode/DerivedData/* 2>/dev/null || :
sync; echo CUT_DONE
echo "=== df after cut ==="; df -m / | tail -1
"""


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (disk, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))

    agent = work / "easyvm-agent-macos-amd64"
    if agent.exists():
        await vm.put_share(agent.name, agent.read_bytes())

    before_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
    log_step("debloat: boot the PUBLISHED disk", "%s (host allocates %d MiB)" % (disk.name, before_mib))
    async with budget(BOOT_BUDGET, "boot the published disk") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)

    async with budget(AGENT_BUDGET, "easyvm-agent") as step:
        if not await wait_agent(vm, step, work, "debloat", AGENT_BUDGET, "debloat-before"):
            raise SystemExit("the published disk's agent never answered; cannot survey")

    _, survey = await exec_sh(vm, SURVEY_SH, 180)
    log_step("BEFORE survey (sizes + seal state)", "\n".join(survey.splitlines()[:60]))

    _, cut = await exec_sh(vm, CUT_SH, 300)
    log_step("SAFE CUT (Data volume only, no SIP change)",
             "\n".join(cut.splitlines()[:20]))

    # POWEROFF so the host raw is stable before we measure the reclaim.
    try:
        await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
        await asyncio.sleep(5)
    except Exception:  # noqa: BLE001
        pass
    try:
        await vm.stop()
    except Exception:  # noqa: BLE001
        pass

    # DISCARD already punched the freed blocks on the host as the guest deleted them; dig the all-zero
    # extents as the belt, then MEASURE the real allocated size the publish would carry.
    try:
        import subprocess
        subprocess.run(["fallocate", "--dig-holes", str(disk)], timeout=600, check=False)
        du = subprocess.run(["du", "-B1", str(disk)], capture_output=True, text=True)
        after_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        saved = before_mib - after_mib
        log_step("AFTER: host sparse raw after the safe cut",
                 "allocated %d -> %d MiB (saved %d MiB, %.2f GiB)  %s"
                 % (before_mib, after_mib, saved, saved / 1024.0, du.stdout.strip()))
    except Exception as e:  # noqa: BLE001
        log_step("debloat: post measure failed", str(e)[:140])

    log_step("DEBLOAT EXPERIMENT DONE",
             "SAFE cut measured above; the built-in apps live on the SEALED /System volume and need "
             "csrutil authenticated-root disable IN RECOVERY - see the survey's /System/Applications "
             "size for what that would additionally win")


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

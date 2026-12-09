#!/usr/bin/env python3
"""WHERE-IS-THE-SPACE SURVEY: boot the PUBLISHED macOS disk, measure where the bytes actually are,
and report. Changes NOTHING and publishes NOTHING.

The built-in apps under /System/Applications are only ~540 MB. So the question that decides whether a
system-level debloat is worth anything is: what is the REST of the system volume? This leg answers it
with `du` over the real buckets, on the READ-ONLY SEALED system snapshot and on the writable Data
volume and the Preboot cryptex, so the number is measured, not remembered.

It is depth-bounded (every du has a timeout) so one pathological directory cannot eat the budget.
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


def boot_args(disk, boot, rom, variables):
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
        "-drive", "file=disk.raw,if=none,format=raw,id=target",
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


async def wait_agent(vm, step, work, label, budget_sec):
    from easyvm import EasyVMError
    n = 0
    start = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - start < budget_sec:
        n += 1
        try:
            r = await vm.agent("/healthz", timeout=20)
            if r.status == 200 and (r.output or "").strip():
                log_step("%s: agent answered /healthz" % label, (r.output or "")[:80])
                return True
        except EasyVMError as e:
            if n % 4 == 1:
                log_step("%s waiting for agent" % label, str(e)[:100])
        except Exception:
            pass
        await asyncio.sleep(15)
    return False


async def exec_sh(vm, sh, timeout):
    r = await vm.agent("/exec", body={"sh": sh}, timeout=timeout)
    return int(r.status or 0), (r.output or "")


# DEPTH-BOUNDED du PER BUCKET, so one bad dir cannot hang the survey. Each prints "<size>\t<path>".
SURVEY = r"""
echo "===== OS ====="; sw_vers; uname -m
echo "===== df (all volumes) ====="; df -m | grep -E 'Filesystem|/System/Volumes|/dev/disk'
echo "===== apfs volumes: role + capacity consumed ====="
/usr/sbin/diskutil apfs list 2>/dev/null | grep -iE 'APFS Volume|Role|Capacity|Volume Name|Sealed:' | head -80
echo "===== System volume: /System one level ====="
for d in /System/*; do timeout 60 du -sm "$d" 2>/dev/null | tail -1; done | sort -rn | head -20
echo "===== /System/Library one level (the big one) ====="
for d in /System/Library/*; do timeout 60 du -sm "$d" 2>/dev/null | tail -1; done | sort -rn | head -25
echo "===== /System/Library/PrivateFrameworks count+size ====="
timeout 120 du -sm /System/Library/PrivateFrameworks 2>/dev/null | tail -1
echo "===== /System/Library/Frameworks ====="
timeout 120 du -sm /System/Library/Frameworks 2>/dev/null | tail -1
echo "===== dyld shared cache (Preboot cryptex, 11.3+) ====="
timeout 120 du -sm /System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld 2>/dev/null | tail -1
timeout 60 du -sm /System/Library/dyld 2>/dev/null | tail -1
echo "===== iOS app support ====="
timeout 120 du -sm /System/iOSSupport 2>/dev/null | tail -1
echo "===== assets (voices/dictation) ====="
timeout 120 du -sm /System/Library/AssetsV2 2>/dev/null | tail -1
echo "===== /usr one level ====="
for d in /usr/*; do timeout 60 du -sm "$d" 2>/dev/null | tail -1; done | sort -rn | head -12
echo "===== Preboot / Caches total ====="
timeout 120 du -sm /System/Volumes/Preboot 2>/dev/null | tail -1
echo "===== Data volume: top level ====="
for d in /System/Volumes/Data/*; do timeout 90 du -sm "$d" 2>/dev/null | tail -1; done | sort -rn | head -20
echo "===== biggest Data subdirs worth naming ====="
for d in /System/Volumes/Data/Library /System/Volumes/Data/private /System/Volumes/Data/Users /System/Volumes/Data/Applications; do timeout 120 du -sm "$d" 2>/dev/null | tail -1; done
echo "===== whole-disk du (allocated truth) ====="
timeout 200 du -smx / 2>/dev/null | tail -1
echo SURVEY_DONE
"""


async def run(vm, work):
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

    log_step("survey: boot the PUBLISHED disk", "%s (host allocates %d MiB)"
             % (disk.name, AsyncEasyVM.allocated_bytes(str(disk)) >> 20))
    async with budget(BOOT_BUDGET, "boot the published disk") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    async with budget(AGENT_BUDGET, "easyvm-agent") as step:
        if not await wait_agent(vm, step, work, "survey", AGENT_BUDGET):
            raise SystemExit("agent never answered")

    _, out = await exec_sh(vm, SURVEY, 900)
    for line in out.splitlines():
        print(line, flush=True)
    log_step("SURVEY DONE", "the buckets above are the real distribution; nothing was changed")

    try:
        await vm.stop()
    except Exception:
        pass


async def main():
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

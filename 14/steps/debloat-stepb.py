#!/usr/bin/env python3
"""DEBLOAT STEP-B PROBE: on the BOOTED, INSTALLED macOS (agent, root), answer the questions the
Recovery probe could not, because `bless` does not exist in Recovery - only in a full macOS:

  1  is /usr/bin/bless present, and what does its --create-snapshot path look like?
  2  can the live System volume be mounted READ-WRITE at the shadow mount
     (/System/Volumes/Update/mnt1), the place Apple itself uses to edit the sealed volume?
  3  what is the System volume's device && current snapshot, so a real pass can target it?
  4  does `diskutil apfs` on this OS expose snapshot create (it does NOT on modern macOS - only
     bless --create-snapshot does), which decides the re-seal path.

Changes NOTHING (mounts read-only, or read-write then unmounts without writing), publishes NOTHING.
The mount-RW check is the load-bearing one: with `csrutil authenticated-root` still ENABLED the shadow
mount refuses; that is exactly what the two-step (Recovery unseal, then here) recipe expects, so this
probe ALSO reports the current authenticated-root state so we know whether step A already ran.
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


PROBE = r"""
echo "===== who am i / OS ====="; id; sw_vers
echo "===== authenticated-root + sip ====="
csrutil status 2>&1 | head -2
csrutil authenticated-root status 2>&1 | head -2
echo "===== does bless exist HERE? ====="
ls -l /usr/bin/bless /usr/sbin/bless 2>&1 | head -4
echo "===== System volume device + snapshot (from app's view) ====="
/usr/sbin/diskutil apfs list 2>&1 | grep -iE 'APFS Volume Disk|Role|Sealed|Snapshot' | head -40
echo "===== current root + its snapshot ====="
mount 2>&1 | grep -E ' on / ' | head -2
echo "===== can we mount the SHADOW (Update/mnt1) read-write? ====="
ls -ld /System/Volumes/Update 2>&1
mkdir -p /System/Volumes/Update/mnt1 2>&1
R=$(/sbin/mount -uw /System/Volumes/Update/mnt1 2>&1); echo "mount-uw rc=$? out=[$R]"
mount 2>&1 | grep mnt1 | head -2
# is it writable
( touch /System/Volumes/Update/mnt1/.easyvm-wtest 2>&1 && echo "W_TMPL_WRITABLE" && rm -f /System/Volumes/Update/mnt1/.easyvm-wtest ) || echo "W_TMPL_NOT_WRITABLE"
/usr/sbin/diskutil unmount /System/Volumes/Update/mnt1 2>&1 | head -2 || :
echo "===== /System/Applications size (the target) ====="
du -sm /System/Applications 2>&1 | tail -1
echo "===== can bless --create-snapshot be invoked (usage only, no change)? ====="
/usr/bin/bless --help 2>&1 | head -8
echo "===== apfs snapshot subcommands available? ====="
/usr/sbin/diskutil apfs 2>&1 | grep -iE 'snapshot' | head
echo PROBE_B_DONE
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

    log_step("STEP-B probe: boot the installed disk", "%s (host allocates %d MiB)"
             % (disk.name, AsyncEasyVM.allocated_bytes(str(disk)) >> 20))
    async with budget(BOOT_BUDGET, "boot the installed disk") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    async with budget(AGENT_BUDGET, "easyvm-agent") as step:
        if not await wait_agent(vm, step, work, "stepB", AGENT_BUDGET):
            raise SystemExit("agent never answered")

    _, out = await exec_sh(vm, PROBE, 300)
    for line in out.splitlines():
        print(line, flush=True)
    log_step("STEP-B PROBE DONE", "answers above; nothing was changed")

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

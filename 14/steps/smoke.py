#!/usr/bin/env python3
"""macOS 14 (Sonoma) SMOKE - boot the PUBLISHED disk and PROVE the agent answers inside it.

= WHAT THE INSTALL LEG CANNOT CLAIM =====================================================

`install.py` stops at STAGED: the system is copied and the first-boot payload is in place, but the
disk has never been BOOTED. A disk that installs can still fail to boot, fail to auto-login, or boot
to a desktop with no `easyvm-agent` running - and then nothing can drive it. This smoke is the only
place that makes the claim a person actually cares about:

    the published macOS 14 disk boots to a running system, and `easyvm-agent` answers /exec.

= HOW IT DRIVES THE GUEST WITHOUT A LOGIN ===============================================

The first-boot daemon (`org.easyvm.firstboot`) installs `easyvm-agent` and starts it with
`-connect 172.30.0.1:47590`: the agent DIALS OUT to the daemon's reverse listener at boot (NAT allows
outbound, not inbound). So this leg does not ssh and does not log in - it launches the disk and waits
for the agent's connection to arrive on that listener, then speaks the agent's own protocol through
`vm.agent()` (`/healthz`, then `/exec`).

A disk that reaches STAGED but whose firstboot failed (e.g. the agent was never in the HTTP share)
will boot to a desktop and NEVER dial in, so `/healthz` times out - and THAT is the failure this leg
exists to catch.

= WHAT IT PUBLISHES =====================================================================

Nothing. `out:` is empty, so the stage reports "no disk to publish" and the artifact is the
recording plus `smoke-desktop.png`. It reads the tag the install leg published and writes nothing,
so it is safe to run at any time and two runs cannot clobber each other.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import sys

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

# THE REPO ROOT (for `lib`) AND THIS STAGE'S OWN DIRECTORY. Same insert as install.py.
STEPS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(STEPS.parent.parent))
sys.path.insert(0, str(STEPS))

from lib import walk  # noqa: E402

BOOT_BUDGET = 25 * 60       # power-on to the agent answering
AGENT_BUDGET = 20 * 60      # the boot + firstboot + agent install can take minutes


def boot_args(disk: str, boot: str, rom: str, variables: str) -> list[str]:
    """THE SAME MACHINE install.py BOOTS, MINUS THE RECOVERY MEDIUM AND THE 9p SHARE.

    A smoke that boots a DIFFERENT machine from the one the next stage would is measuring itself,
    not the artifact. So this keeps install_args's machine, CPU, firmware and devices byte-for-byte,
    and changes only two things: no `recovery.dmg`/`usb-storage` pair (there is nothing to install
    from), and no `-virtfs` (firstboot fetches the agent over the HTTP share, not 9p). The target
    disk stays `bootindex=1`, behind OpenCore's `boot.img` at `bootindex=0`, exactly as install boots
    it - so OpenCore picks the installed system the same way.
    """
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
        # THE INSTALLED DISK IS THE ONLY BLOCK MEDIUM - no recovery USB.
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
        # THE TAP NETWORK: the guest reaches the daemon's HTTP share (172.30.0.1:8080) and its reverse
        # agent listener (172.30.0.1:47590) on this bridge - the same one install uses.
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


async def wait_for_agent(vm: AsyncEasyVM, step, step_work) -> str:
    """Poll the reverse agent until `/healthz` answers. The guest dials IN; we just wait for it.

    MEASURED SHAPE: the agent is started by the first-boot daemon inside the freshly booted system,
    so the wait covers power-on -> OpenCore -> XNU -> the installed userspace -> launchd running
    org.easyvm.firstboot -> it fetching the agent over HTTP -> installing it -> the agent dialing the
    daemon. That is minutes, not seconds, hence AGENT_BUDGET.
    """
    # `vm.agent` RAISES `EasyVMError("agent healthz: the guest agent has not connected yet")` while
    # the guest is still booting - the daemon has the reverse listener but nobody has dialled in. That
    # is the NORMAL early state for minutes (power-on -> OpenCore -> XNU -> userspace -> firstboot
    # installs the agent -> it dials), so an exception here is "not yet", not a failure. MEASURED: the
    # first version let that exception escape and the smoke "failed in 112s" on the very first poll.
    from easyvm import EasyVMError
    n = 0
    while True:
        # KEEP A FRAME OF THE BOOT, ONCE A MINUTE. When the agent never dials in, the screen is the
        # only evidence of WHY - an Apple logo that never leaves, a panic, a bootloop - and a failed
        # smoke with no picture is a dead end. `smoke-boot-NN.png` lands in the artifact.
        n += 1
        if n == 1 or n % 4 == 0:
            try:
                frame = await vm.screenshot()
                (step_work / ("page-boot-%02d.png" % n)).write_bytes(frame.png)
            except Exception as e:  # noqa: BLE001 - a missing frame must not stop the wait
                step.note("no frame yet: %s" % str(e)[:80])
        try:
            r = await vm.agent("/healthz", timeout=20)
        except EasyVMError as e:
            step.note("waiting for easyvm-agent to dial in: %s" % str(e)[:120])
            await asyncio.sleep(15)
            continue
        if r.status == 200 and (r.output.strip() or ""):
            step.note("the agent answered /healthz: %r" % r.output[:80])
            return r.output
        step.note("waiting for easyvm-agent to dial in (status %s): %s"
                  % (r.status, (r.output or "").strip()[:120]))
        await asyncio.sleep(15)


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (disk, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))

    # = PUT THE AGENT IN *THIS RUN'S* HTTP SHARE, BEFORE BOOT ==============================
    #
    # The first-boot daemon fetches `easyvm-agent-macos-amd64` from the daemon's HTTP share
    # (`172.30.0.1:8080/shared/`) at boot. That share is PER-RUN, so it must be filled by whoever
    # boots the disk - the install run filled its own, but this smoke is a different run with an
    # empty share. MEASURED: without this the disk boots to the Setup Assistant and the agent's curl
    # 404s, so it never dials in.
    agent = work / "easyvm-agent-macos-amd64"
    if agent.exists():
        url = await vm.put_share(agent.name, agent.read_bytes())
        log_step("agent staged in this run's HTTP share", url)
    else:
        log_step("no agent binary in work", "firstboot will not find one to install")

    await walk.record(vm, work)

    log_step("boot the PUBLISHED macOS 14 disk", "%s (no recovery medium)" % disk.name)
    async with budget(BOOT_BUDGET, "boot the installed disk") as step:
        await vm.launch(disk=str(disk),
                        args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")

    # OpenCore's picker can appear on a fresh variables store; a few Returns pick the installed system
    # (harmless if the picker does not appear), exactly as install.py does.
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)

    try:
        # = THE CLAIM: THE AGENT IS RUNNING INSIDE THE BOOTED SYSTEM ======================
        log_step("wait for easyvm-agent inside the booted system")
        async with budget(AGENT_BUDGET, "easyvm-agent to answer /healthz") as step:
            await wait_for_agent(vm, step, work)

        # = AND IT CAN RUN A COMMAND - the thing "drive it after the desktop" means =======
        log_step("run a command through the agent")
        r = await vm.agent("/exec", body={"sh":
                          "uname -a; sw_vers 2>/dev/null; echo AGENT_EXEC_OK"}, timeout=60)
        out = r.output or ""
        log_step("agent /exec", out[:400].replace("\n", " | "))
        if "AGENT_EXEC_OK" not in out:
            raise SystemExit("the agent ran /exec but the marker did not come back: %r" % out[:200])

        # = A PICTURE OF THE DESKTOP, for a human ========================================
        frame = await vm.screenshot()
        (work / "smoke-desktop.png").write_bytes(frame.png)
        log_step("kept smoke-desktop.png", "%d bytes" % len(frame.png))

        log_step("SMOKE PASSED", "the published disk booted and the agent runs commands")
    finally:
        # The agent's own /shutdown is the clean stop; fall back to the driver stop.
        try:
            await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
            await asyncio.sleep(5)
        except Exception:  # noqa: BLE001 - a shutdown that fails must not hide the result
            pass
        await vm.stop()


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

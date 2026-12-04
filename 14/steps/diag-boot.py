#!/usr/bin/env python3
"""DIAGNOSTIC: boot the UNPATCHED recovery.dmg and record whether the screen ever leaves the
Apple-logo / boot bar, so the 25% freeze can be attributed to the image or to the patch.

= THE QUESTION, AND WHY THIS IS NOT THE INSTALL ========================================

On the GitHub runner the PATCHED sonoma recovery freezes at ~25% of the boot progress bar and
`rc.cdrom.sh` never runs (share stays empty). Two candidates:

  A. the Apple BaseSystem.dmg does not boot on that runner at all (image / hardware), or
  B. our patch of rc.cdrom.sh breaks the boot.

This file boots the SAME recovery.dmg with NO patch and samples the screen for `DURATION` seconds.
If it also freezes at 25%, the answer is A - the image, not our code. If it reaches the recovery
menu, the answer is B - the patch.

It never installs and never talks to the share. It only reports `mean brightness` and the fraction
of pixels that moved versus the previous frame, every `SAMPLE` seconds, to the log-stream.
"""

from __future__ import annotations

import asyncio
import os
import pathlib

from easyvm.asyncvm import AsyncEasyVM, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent

import sys as _sys
_sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
_sys.path.insert(0, str(STEPS))
from lib import walk  # noqa: E402

from install import install_args  # noqa: E402  (reuse the exact boot args)

BOOT_BUDGET = 20 * 60
DISK_GB = 128
SAMPLE = 20.0
DURATION = 14 * 60


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    recovery = work / "recovery.dmg"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (recovery, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s" % (p.name, p))
    if not disk.exists():
        await asyncio.to_thread(walk.create_disk, disk, DISK_GB)

    log_step("DIAG boot the UNPATCHED recovery - no patch, no install",
             "%s (no patch)" % recovery.name)
    async with budget(BOOT_BUDGET, "boot the unpatched recovery") as step:
        await vm.launch(disk=str(disk),
                        args=install_args(str(disk), str(recovery), str(boot),
                                          str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")

    try:
        prev = None
        n = 0
        while n * SAMPLE < DURATION:
            frame = await vm.screenshot()
            mean = frame.mean_brightness()
            moved = 0.0 if prev is None else frame.differs_from_frame(prev)
            # a frame that "moved" a little every sample is a spinning/loading bar; a frozen
            # screen has moved == 0.0 for every sample after the first.
            log_step("  diag t=%3ds" % int(n * SAMPLE),
                     "mean=%.1f  moved=%.3f" % (mean, moved))
            prev = frame
            n += 1
            await asyncio.sleep(SAMPLE)
        log_step("DIAG done", "sampled %d frames over %ds - see the means above" % (n, DURATION))
    finally:
        await vm.stop()


async def main() -> int:
    work = pathlib.Path(os.environ.get("EASYVM_WORK", ".")).resolve()
    base = os.environ.get("EASYVM_DAEMON", "http://daemon:8080")
    vm = AsyncEasyVM(base=base, work=str(work))
    await run(vm, work)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

#!/usr/bin/env python3
"""DEBLOAT-PROBE: boot Recovery against the PUBLISHED disk and REPORT whether the System volume can be
unsealed and remounted writable. Changes NOTHING, publishes NOTHING.

This is step 1 of the system-level debloat experiment. Before a destructive pass that deletes from the
SEALED /System snapshot, we must prove on THIS Recovery image (Intel + QEMU) that:
  * /usr/bin/csrutil exists and can report/toggle authenticated-root,
  * the System APFS volume can be mounted read-write at a shadow mountpoint,
  * the APFS volume group can be re-snapshotted (bless --create-snapshot).
The Recovery-side answer is produced by `recovery/launch.sh`'s DEBLOAT-PROBE branch; this step just
boots Recovery with the marker and reads the answer back.

It reuses install.py's exact Recovery boot (install_args, stage_files, make_picker_boot, the picker
click) so the boot that reaches launch.sh is the SAME boot the install leg uses - not a new, untested
one.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import pathlib
import shutil
import sys

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(STEPS.parent.parent))
sys.path.insert(0, str(STEPS))


def _load_install():
    """Import 14/steps/install.py as a module so we reuse its EXACT boot helpers, not a copy."""
    spec = importlib.util.spec_from_file_location("easyvm_install14", str(STEPS / "install.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BOOT_BUDGET = 25 * 60
PROBE_BUDGET = 20 * 60


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    inst = _load_install()

    disk = work / "disk.raw"
    recovery = work / "recovery.dmg"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (disk, recovery, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))

    # a pristine NVRAM copy so we can force the picker (same reason Phase C does it)
    variables_pristine = work / "macos.vars.pristine"
    if not variables_pristine.exists():
        await asyncio.to_thread(shutil.copyfile, variables, variables_pristine)

    # stage the Recovery payload (launch.sh + firstboot + packages + account) exactly as install.py
    share = await inst.stage_files(vm, work)
    daemon_work = os.environ.get("EASYVM_DAEMON_WORK") or str(work)
    ninep_dir = daemon_work.rstrip("/") + "/installstate"

    # PATCH THE RECOVERY IMAGE IN A COPY, EXACTLY AS install.py DOES. Without this the recovery is
    # pristine Apple: it draws its OWN menu and never execs launch.sh, so the DEBLOAT-PROBE branch
    # never runs and the 9p log stays at 0 bytes (MEASURED: run 48232159581 waited on 0 bytes forever).
    # Keep the pristine bytes so a diagnostic can still boot the raw image if ever needed.
    pristine = work / "recovery-pristine.dmg"
    if not pristine.exists():
        await asyncio.to_thread(shutil.copyfile, recovery, pristine)
    log_step("patch the recovery image", "mount installstate (9p) -> %s" % ninep_dir)
    await asyncio.to_thread(inst.patch_image, str(recovery))

    boot_probe = work / "boot-probe.img"
    await asyncio.to_thread(inst.make_picker_boot, boot, boot_probe)
    await asyncio.to_thread(shutil.copyfile, variables_pristine, variables)
    (share / "DEBLOAT-PROBE").write_text("1\n")

    log_step("DEBLOAT-PROBE: boot Recovery (picker) to answer the unseal question")
    async with budget(BOOT_BUDGET, "boot Recovery for the probe") as step:
        await inst.safe_launch(vm, disk=str(disk),
                               args=inst.install_args(str(disk), str(recovery), str(boot_probe),
                                                       str(rom), str(variables), ninep_dir),
                               overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")

    # select macOS Base System in the picker (same geometry as Phase C)
    import io
    import numpy as np
    from PIL import Image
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
            if shots <= 3 or shots % 5 == 0:
                log_step("probe picker poll", "%dx%d mean %.1f" % (w, h, mean))
            if w >= 1200 and 1.0 < mean < 60.0:
                (work / "picker-probe.png").write_bytes(fr.png)
                sx = w / 1920.0
                sy = h / 1080.0
                await vm.click(int(885 * sx), int(543 * sy))
                await asyncio.sleep(2)
                await vm.key("ret")
                picked = True
                break
        except Exception as e:  # noqa: BLE001
            log_step("probe picker poll", "no frame: %s" % str(e)[:60])
        await asyncio.sleep(3)
    if not picked:
        log_step("probe: picker not detected, pressing Return")
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)

    async with budget(PROBE_BUDGET, "the DEBLOAT-PROBE pass") as step:
        seen = await inst.wait_for_marker(share, step, "DEBLOAT-PROBE-DONE")

    # the branch dumps the probe to the share as debloat-probe.txt AND into m14.log
    probe_txt = ""
    try:
        probe_txt = (share / "debloat-probe.txt").read_text(errors="replace")
    except OSError:
        pass
    if not probe_txt:
        probe_txt = seen
    for line in probe_txt.splitlines():
        print(line, flush=True)
    log_step("DEBLOAT-PROBE DONE", "the probe output above is the answer; nothing was changed")

    try:
        await vm.stop()
    except Exception:  # noqa: BLE001
        pass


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

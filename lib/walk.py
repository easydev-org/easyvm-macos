"""THE HOST-SIDE HELPERS THE macOS LEGS SHARE - three functions, no screen reading.

= WHY THIS IS SMALL ===================================================================

This module used to be the shared GUI walk library: `one_picture`, `wait_for_page`,
`type_into`, `_blank`, `_best_shift` and an OCR reader, all built for legs that drove an
installer by clicking pixels and comparing screenshots. Those legs are gone, and the macOS legs
that remain (14 install, 14->15, 14->26) never click a pixel or read a page: they drive everything
through the guest agent (`vm.agent("/exec", ...)`), an installer that runs unattended, and a
9p-shared script. So the picture/OCR machinery is dead code, and what is left is only the three
host-side file operations a leg genuinely needs.

    record()         start a session recording, best-effort (evidence, never the verdict)
    create_disk()    a sparse raw disk, made host-side, because it is a file and not a machine
    publish_ready()  give the installed disk the name the stage publishes

Anything that compares frames, reads text off the screen, or clicks a coordinate does not belong
here any more.
"""

from __future__ import annotations

import os
import pathlib
import subprocess


async def record(vm, work: pathlib.Path) -> None:
    """START A RECORDING of the session, so a failed leg leaves a video to look at.

    A RECORDING IS NOT PART OF THE VERDICT. It is opened after the guest is launched, it changes
    nothing the leg checks (it is a separate daemon-side job), and a failure to start it must not
    fail the leg - a missing video costs the next person a re-run, a failed install costs a run.
    """
    try:
        await vm.start_recording(str(work / "install.mp4"))
    except Exception as e:  # noqa: BLE001 - see above: a video is evidence, not the verdict
        import sys
        print("::warning::could not start the recording: %s" % e, file=sys.stderr)


def create_disk(path: pathlib.Path, gigabytes: int) -> None:
    """An empty SPARSE RAW disk, made HOST-SIDE because it is a file and not a machine.

    THE SIZE IS THE CALLER'S, because it differs per leg and a shared default would silently
    change it.
    """
    r = subprocess.run(["truncate", "-s", "%dG" % gigabytes, str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("truncate: %s" % (r.stderr or r.stdout))


# = THE DISK THE STAGE PUBLISHES IS NOT THE FILE THE INSTALLER WROTE ====================
#
# MEASURED on a run that had already PASSED: each `install.py` created `work/disk.raw`, installed
# into it, checked its allocated size - and then the publish step looked for `work/<matrix.out>`,
# a DIFFERENT NAME. So `push the disk` was skipped on every success, and a green leg produced no
# artifact at all.
#
# THE RENAME HAPPENS AFTER `vm.stop()` AND BEFORE THE FLOOR IS CHECKED IN THE CALLER, because
# `du` must read a file no qemu still holds open.
def publish_ready(disk: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """Give the installed disk the name the stage publishes, and return that path.

    A no-op when `disk` and `out` are already the same path, so a leg whose stage has no `out`
    (an `out` of "") does not lose the disk.
    """
    if disk.resolve() == out.resolve():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    os.replace(str(disk), str(out))
    return out

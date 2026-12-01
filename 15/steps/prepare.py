#!/usr/bin/env python3
"""macos 15 — PREPARE: take the recovery image and the three firmware files out of their tars.

= WHAT THIS REPLACES, AND WHY IT IS THE SAME PROBLEM THE LINUX LEGS HAD ==================

    The tags this family has today hold tar archives:

        "assets": ["macos-recovery-sequoia:recovery.dmg.tar", "macos-firmware-15:macos-firmware.tar"]

    and every consumer has had to `tar -xf` past them. A TAG IS THE FILE NOW.

= AND THIS MEDIUM IS NOT ONE ARCHIVE, IT IS TWO, ONE OF WHICH HOLDS THREE FILES =========

    `macos-firmware-15` is a tar of `boot.img`, `macos.rom` and `macos.vars` - three files that the
    guest boots through separately. `stage-python.yml` pulls ONE FILE PER TAG, so they are published
    as three tags:

        macos-firmware-15-boot   boot.img
        macos-firmware-15-rom    macos.rom
        macos-firmware-15-vars   macos.vars

    THE OLD TAGS ARE LEFT IN PLACE. This stage reads them and writes the new ones; it does not
    delete tags, because a publish is not a place to decide that nothing else uses a name.

= THE RECOVERY IMAGE HAS NO PIN ========================================================

    Its catalogue row is a `resolve:` entry (see `.github/workflows/artifacts-publish.yml`), so
    there is no sha256 to check. What is checked is that the archive holds exactly one file and that
    it is not itself an archive of several - the failure that would otherwise reach the guest as a
    tar and fail its firmware.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import tarfile

from easyvm.assets import push_many
from easyvm.oci import Registry
from easyvm.progress import human_bytes, step as log_step

RECOVERY_TAG = "macos-recovery-sequoia"
RECOVERY_FILE = "recovery.dmg"

FIRMWARE_TAG = "macos-firmware-15"
# each: (filename inside the tar, the tag it is published under, the name the script asks for)
# = THE THIRD FILE IS NAMED `macos.vars.template` INSIDE THE ARCHIVE =====================
#
# MEASURED on run 46580730769: the prepare stage wrote boot.img and macos.rom and then stopped with
#     macos-firmware.tar is missing macos.vars
# because the archive holds `macos.vars.template`, not `macos.vars`. `scripts/build-firmware.py`
# says why in its own words: "the vars file is named `.template` because qemu WRITES to it and each
# guest needs its own copy". So the row is (name inside the tar, tag, name the script asks for) and
# the first two need not match the third.
FIRMWARE_FILES = (
    ("boot.img", "macos-firmware-15-boot", "boot.img"),
    ("macos.rom", "macos-firmware-15-rom", "macos.rom"),
    ("macos.vars.template", "macos-firmware-15-vars", "macos.vars"),
)


def extract_one(raw: pathlib.Path, dest: pathlib.Path) -> None:
    """`dest` <- the single file inside `raw`, or `raw` itself when it is already a file."""
    if not tarfile.is_tarfile(raw):
        raw.replace(dest)
        log_step("  %s was already a FILE" % dest.name)
        return
    with tarfile.open(raw) as tf:
        members = [m for m in tf.getmembers() if m.isfile()]
        if len(members) != 1:
            raise SystemExit("%s holds %d files, not one - refusing to guess" % (raw.name, len(members)))
        m = members[0]
        log_step("  unpacking %s" % m.name, human_bytes(m.size))
        with tf.extractfile(m) as src, open(dest, "wb") as dst:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                dst.write(chunk)
    raw.unlink(missing_ok=True)


def extract_named(raw: pathlib.Path, wanted: dict[str, pathlib.Path]) -> None:
    """Write each of `wanted` out of the tar `raw`, by its name inside the archive.

    THE FIRMWARE ARCHIVE HOLDS THREE FILES AND THIS IS WHERE THEY ARE SEPARATED. A missing member
    is an error rather than a skip: a guest booted without `macos.vars` is not this leg.
    """
    if not tarfile.is_tarfile(raw):
        raise SystemExit("%s is not the firmware archive (expected a tar of %s)"
                         % (raw.name, ", ".join(wanted)))
    found = set()
    with tarfile.open(raw) as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            base = os.path.basename(m.name)
            target = wanted.get(base)
            if target is None:
                continue
            log_step("  %s -> %s" % (base, target.name), human_bytes(m.size))
            with tf.extractfile(m) as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
            found.add(base)
    missing = sorted(set(wanted) - found)
    if missing:
        raise SystemExit("%s is missing %s" % (raw.name, ", ".join(missing)))


async def prepare(work: pathlib.Path) -> None:
    work = pathlib.Path(work)
    repo = os.environ.get("EASYVM_PUBLISH_REPOSITORY", "easydev-org/easyvm-macos")
    # SEE THE WINDOWS LEGS: the default 120 s read timeout fires on a large layer. These are
    # smaller (847 MiB recovery, 258 MiB firmware) but the same reason applies, and a prepare that
    # dies on a slow read costs a whole leg.
    registry = Registry("ghcr.io", repo, token=os.environ.get("GITHUB_TOKEN", ""), timeout=600.0)

    log_step("recovery image", RECOVERY_TAG)
    raw = work / "recovery.dmg.tag"
    await asyncio.to_thread(registry.pull, RECOVERY_TAG, raw)
    recovery = work / RECOVERY_FILE
    await asyncio.to_thread(extract_one, raw, recovery)

    log_step("firmware", FIRMWARE_TAG)
    raw = work / "macos-firmware.tar"
    await asyncio.to_thread(registry.pull, FIRMWARE_TAG, raw)
    wanted = {name: work / out for name, _tag, out in FIRMWARE_FILES}
    await asyncio.to_thread(extract_named, raw, wanted)
    raw.unlink(missing_ok=True)

    pushes = [(RECOVERY_TAG, recovery)]
    pushes += [(tag, work / out) for _name, tag, out in FIRMWARE_FILES]
    log_step("publish %d file(s)" % len(pushes))
    digests = await push_many(registry, pushes)
    for tag, digest in digests.items():
        log_step("published", "%s -> %s" % (tag, digest))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(prog="prepare.py")
    ap.add_argument("--work", default=os.environ.get("EASYVM_WORK", "/work"))
    a = ap.parse_args()
    asyncio.run(prepare(pathlib.Path(a.work)))

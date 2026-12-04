#!/usr/bin/env python3
"""macOS 14 (Sonoma) — PREPARE: four files, four tags, and no tar anywhere.

= WHY 14 AND NOT 15 ===================================================================

macOS 15 tightened things that 14 does not: dockur's own issue tracker records `versions 15 and above
is unable to sign in to Apple services`, and 26's recovery runs slowly for reasons nobody has pinned.
14 is the last release where the recovery boot and the Setup Assistant behave the way our walk
already knows how to drive, so it is where a fully automatic install is worth building first.

= THE RECOVERY IMAGE COMES FROM APPLE, NOT FROM A PACKAGE WE MIRRORED ==================

`scripts/fetch-recovery.py` asks `osrecovery.apple.com` for it with the model identifier that release
shipped on (`Mac-827FAC58A8FDFA22` for Sonoma) and downloads the `BaseSystem.dmg` Apple's CDN hands
back. That is the same three requests dockur's installer makes, and it means the leg does not depend
on a copy of the image staying alive in a registry - which is the one input here that Apple can
refresh at any time. THE MIRRORED TAG STILL EXISTS (`macos-recovery-sonoma`) and is what this stage
pulls, because a leg reads ghcr and never the open internet; the publish workflow is what refills it
from Apple.

= A TAG IS ONE FILE ====================================================================

    macos-recovery-sequoia          recovery.dmg
    macos-firmware-15-boot          boot.img
    macos-firmware-15-rom           macos.rom
    macos-firmware-15-vars          macos.vars   (published from `macos.vars.template`)

That is the whole stage: pull the four, hand them to the leg, publish them back under the same tags
so it can be run again from its own output.

= IT USED TO BE TWO TARS ===============================================================

    `macos-recovery-sequoia.tar`    one image inside a wrapper
    `macos-firmware-15.tar`         THREE files inside one wrapper

A tar for a single image is a second format for the same bytes, and the rule for this repository is
that one tag holds one file - the same rule the Windows media follow (`iso-windows-11`, not
`iso-windows-11.tar`). The three-file firmware was the one place a wrapper bought something: it kept
`boot.img`, `macos.rom` and `macos.vars` at the SAME RELEASE. That is kept by the workflow naming all
three with one `matrix.release`, and by this stage pulling all four CONCURRENTLY from one release.

= `macos.vars` IS NAMED `.template` WHERE IT IS PUBLISHED ==============================

    qemu WRITES to the vars file it is given, so the artifact must carry the untouched template and
    each guest needs its own copy. Published as `...-vars`, written locally as `macos.vars`, and the
    rename is the only thing the tar ever did that still has to happen.

= THE RECOVERY IMAGE HAS NO PIN ========================================================

    Its catalogue row is a `resolve:` entry (see `.github/workflows/artifacts-publish.yml`), so there
    is no sha256 to check. What is checked is that the file arrives at the size the catalogue states.
"""

from __future__ import annotations

import asyncio
import os
import pathlib

from easyvm.assets import pull_many, push_many
from easyvm.oci import Registry
from easyvm.progress import human_bytes, step as log_step

RECOVERY_TAG = "macos-recovery-sonoma"
RECOVERY_FILE = "recovery.dmg"

# = THE FIRMWARE IS SHARED WITH THE 15 LEG, ON PURPOSE ================================
#
# `macos-firmware-15-*` is OpenCore plus its own OVMF build, and it is NOT tied to a macOS release:
# the same three files boot Sequoia and Sonoma on this cluster (measured - the 14 experiment above
# reached `HANDOFF TO XNU` with exactly these bytes). A second copy under a `-14` name would be two
# artifacts that must be kept identical, which is the shape of bug that makes one of them drift.
FIRMWARE_TAG = "macos-firmware-15"
FIRMWARE_FILES = (
    ("boot.img", "macos-firmware-15-boot", "boot.img"),
    ("macos.rom", "macos-firmware-15-rom", "macos.rom"),
    ("macos.vars.template", "macos-firmware-15-vars", "macos.vars"),
)

# = THE AGENT BINARY, MIRRORED INTO THIS REPOSITORY'S PACKAGE ==========================
#
# `macos-asset-easyvm-agent` holds the Darwin/amd64 build of `easydev-org/easyvm-agent`, the same
# agent the Windows leg runs - our own protocol (`/healthz`, `/exec`), not QGA. The first-boot daemon
# installs it as `/usr/local/bin/easyvm-agent`. prepare.py pulls it here so `install` reads ghcr only.
AGENT_TAG = "macos-asset-easyvm-agent"
AGENT_FILE = "easyvm-agent-macos-amd64"


async def prepare(work: pathlib.Path) -> None:
    work = pathlib.Path(work)
    repo = os.environ.get("EASYVM_PUBLISH_REPOSITORY", "easydev-org/easyvm-macos")
    # THE READ TIMEOUT IS 600 s, NOT THE 120 s DEFAULT. MEASURED on the Windows legs: a registry that
    # opens a 7.4 GiB layer and then streams it slowly trips a per-read timeout that is far shorter
    # than the transfer. These files are smaller (a 916 MiB image and a 250 MiB firmware set) but the
    # same reason applies, and a prepare that dies on a slow read costs a whole leg.
    registry = Registry("ghcr.io", repo, token=os.environ.get("GITHUB_TOKEN", ""), timeout=600.0)

    # = ONE TAG, ONE FILE, FOUR PULLS, ALL AT ONCE ====================================
    #
    # There is no tar in this stage any more. Each file arrives from its own tag:
    #
    #     macos-recovery-<release>       -> recovery.dmg
    #     macos-firmware-<release>-boot  -> boot.img
    #     macos-firmware-<release>-rom   -> macos.rom
    #     macos-firmware-<release>-vars  -> macos.vars   (published as `macos.vars.template`)
    #
    # THE `.template` NAME IS THE PUBLISHED ONE AND `macos.vars` IS THE LOCAL ONE, because qemu
    # WRITES to the file it is given: the artifact must carry the untouched template and this stage
    # must hand qemu a copy it is allowed to modify. That rename is the only thing the tar ever did
    # that still has to happen.
    # = AND THE AGENT'S macOS BUILD, WHICH IS THE SIXTH FILE ============================
    #
    # The first boot installs `easyvm-agent` from the share, and this stage is where that binary
    # enters the run - one tag, one file, from ghcr, exactly like every other input. It is NOT the
    # recovery stage's job to fetch it: install reads ghcr only.
    wanted = {
        RECOVERY_FILE: RECOVERY_TAG,
        "boot.img": FIRMWARE_TAG + "-boot",
        "macos.rom": FIRMWARE_TAG + "-rom",
        "macos.vars": FIRMWARE_TAG + "-vars",
        AGENT_FILE: AGENT_TAG,
    }
    log_step("pull %d file(s), one per tag" % len(wanted))
    paths = await pull_many(registry, wanted, work)
    for name, p in paths.items():
        log_step("  %s" % name, human_bytes(p.stat().st_size))

    # AND THEY ARE PUBLISHED BACK UNDER THE SAME TAGS, so this stage can be run again from its own
    # output - the contract the install legs read.
    pushes = [(RECOVERY_TAG, paths[RECOVERY_FILE]),
              (FIRMWARE_TAG + "-boot", paths["boot.img"]),
              (FIRMWARE_TAG + "-rom", paths["macos.rom"]),
              (FIRMWARE_TAG + "-vars", paths["macos.vars"]),
              (AGENT_TAG, paths[AGENT_FILE])]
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

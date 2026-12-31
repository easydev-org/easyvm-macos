#!/usr/bin/env python3
"""Inject evcore.kext into an OpenCore boot.img so it lands in the BootKC.

Why this exists: the first-boot LaunchDaemon installs evcore.kext into
/Library/Extensions and asks `kmutil build-collection` to rebuild the AuxKC, but the
installed system has no matching KDK (23J643), so kmutil fails and the AuxKC keeps
only Apple-signed kexts.  OpenCore's Kernel/Add injects the kext into the boot kernel
collection at boot time, which is the verified route on real macOS 14
(see easy-vm-virtio shims/darwin/evcore_test_real.py) and needs no KDK.

What it does to the 256 MiB boot.img:
  1. find the EFI System Partition in the GPT;
  2. copy the evcore.kext bundle into /EFI/OC/Kexts/evcore.kext;
  3. append an enabled Kernel/Add entry for it to /EFI/OC/config.plist.

Usage:
  scripts/inject-evc-boot.py <boot.img> <evcore.kext dir>

Requires mtools (mtype/mdir/mmd/mcopy) on PATH.
"""
from __future__ import annotations

import os
import pathlib
import plistlib
import struct
import subprocess
import sys
import tempfile

SECTOR = 512
EFI_SYSTEM_GUID = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")  # mixed-endian on disk


def run(argv: list[str], **kw) -> bytes:
    out = subprocess.run(argv, capture_output=True, **kw)
    if out.returncode != 0:
        sys.stderr.write(out.stderr.decode(errors="replace"))
        raise SystemExit(f"command failed: {' '.join(argv)}")
    return out.stdout


def find_esp(img: pathlib.Path) -> tuple[int, int]:
    """Return (byte offset, byte length) of the GPT EFI System Partition."""
    with img.open("rb") as f:
        f.seek(SECTOR)
        hdr = f.read(92)
        sig, _rev, _hsz, _crc, _res, _cur, _bak, _first, _last, _guid, pe_lba, npe, psz, _pcrc = (
            struct.unpack("<8sIIIIQQQQ16sQIII", hdr)
        )
        if sig != b"EFI PART":
            raise SystemExit(f"{img}: no GPT header")
        f.seek(pe_lba * SECTOR)
        for _ in range(npe):
            e = f.read(psz)
            if len(e) < 128 or e[:16] == b"\0" * 16:
                continue
            if e[:16] == EFI_SYSTEM_GUID:
                first, last = struct.unpack("<QQ", e[32:48])
                return first * SECTOR, (last - first + 1) * SECTOR
    raise SystemExit(f"{img}: no EFI System Partition in GPT")


def mdir(img: pathlib.Path, off: int, path: str) -> str:
    return run(["mdir", "-i", f"{img}@@{off}", path]).decode(errors="replace")


def mcopy_tree(img: pathlib.Path, off: int, src: pathlib.Path, dest: str) -> None:
    """Copy a directory tree into the FAT image, creating every directory first.

    `mcopy -s src ::/a/b` copies src's *contents* into ::/a/b rather than creating
    ::/a/b/src (measured with GNU mtools 4.0.48, same note as build-firmware.py), so
    walk the tree and copy file by file.
    """
    run(["mmd", "-i", f"{img}@@{off}", dest])
    for dirpath, dirnames, filenames in os.walk(src):
        rel = pathlib.Path(dirpath).relative_to(src)
        cur = dest + ("/" + rel.as_posix() if str(rel) != "." else "")
        for d in sorted(dirnames):
            run(["mmd", "-i", f"{img}@@{off}", f"{cur}/{d}"])
        for fn in sorted(filenames):
            full = pathlib.Path(dirpath) / fn
            run(["mcopy", "-i", f"{img}@@{off}", "-m", str(full), f"{cur}/{fn}"])


def main() -> int:
    if len(sys.argv) != 3:
        sys.stderr.write(__doc__)
        return 2
    img = pathlib.Path(sys.argv[1])
    kext = pathlib.Path(sys.argv[2])
    if not img.is_file():
        raise SystemExit(f"no boot image at {img}")
    if not (kext / "Contents" / "Info.plist").is_file():
        raise SystemExit(f"{kext}: not a kext bundle (no Contents/Info.plist)")

    off, length = find_esp(img)
    print(f"ESP at byte offset {off} ({length} bytes)")

    # 1. the kext bundle (replace any previous copy: mdeltree is a no-op when absent)
    subprocess.run(["mdeltree", "-i", f"{img}@@{off}", "::/EFI/OC/Kexts/evcore.kext"],
                   capture_output=True)
    mcopy_tree(img, off, kext, "::/EFI/OC/Kexts/evcore.kext")

    # 2. Kernel/Add entry
    cfg = run(["mtype", "-i", f"{img}@@{off}", "::/EFI/OC/config.plist"])
    doc = plistlib.loads(cfg)
    add = doc["Kernel"]["Add"]
    entry = {
        "Arch": "Any",
        "BundlePath": "evcore.kext",
        "Comment": "Easy Hypervisor evcore.kext (evio-channel/shmem/blk/net/gpu)",
        "Enabled": True,
        "ExecutablePath": "Contents/MacOS/evcore",
        "MaxKernel": "",
        "MinKernel": "",
        "PlistPath": "Contents/Info.plist",
    }
    kept = [e for e in add if e.get("BundlePath") != "evcore.kext"]
    kept.append(entry)
    doc["Kernel"]["Add"] = kept
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td) / "config.plist"
        p.write_bytes(plistlib.dumps(doc))
        run(["mcopy", "-o", "-i", f"{img}@@{off}", str(p), "::/EFI/OC/config.plist"])

    # 3. prove what is on the image
    listing = mdir(img, off, "::/EFI/OC/Kexts/evcore.kext/Contents/MacOS")
    if "evcore" not in listing.lower():
        raise SystemExit("evcore binary missing after injection")
    back = plistlib.loads(run(["mtype", "-i", f"{img}@@{off}", "::/EFI/OC/config.plist"]))
    assert any(e.get("BundlePath") == "evcore.kext" and e.get("Enabled") for e in back["Kernel"]["Add"])
    print("injected evcore.kext into Kernel/Add (BootKC injection)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

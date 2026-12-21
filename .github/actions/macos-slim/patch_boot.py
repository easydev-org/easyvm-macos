#!/usr/bin/env python3
"""Patch an OpenCore boot.img for the slim flow.

Two NVRAM settings are needed before macOS will let us modify its sealed system volume and create a
new sealed snapshot:

  csr-active-config = 0x0000087f   SIP off + authenticated-root off (the same value `csrutil disable`
                                   and `csrutil authenticated-root disable` write from Recovery)
  boot-args         = keepsyms=1 amfi_get_out_of_my_way=1
                                   lets the unsigned snapdel2 helper call fs_snapshot() to rename /
                                   delete APFS snapshots

The OpenCore config lives on the FAT EFI system partition at the start of boot.img; mtools edits it
in place (same bytes as the pod scripts patch_bootargs.py / csrval.py).
"""
from __future__ import annotations

import pathlib
import plistlib
import subprocess
import sys
import tempfile

EFI_START = 2048
EFI_SECTORS = 522207
GUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"


def main() -> int:
    args = [a for a in sys.argv[1:] if a not in ("--picker", "--no-csr")]
    picker = "--picker" in sys.argv[1:]
    if len(args) != 1:
        print("usage: patch_boot.py [--picker] <boot.img>", file=sys.stderr)
        return 2
    img = pathlib.Path(args[0])
    with tempfile.TemporaryDirectory() as td:
        efi = pathlib.Path(td) / "efi.bin"
        with open(img, "rb") as f:
            f.seek(EFI_START * 512)
            efi.write_bytes(f.read(EFI_SECTORS * 512))
        cfg = subprocess.run(["mtype", "-i", str(efi), "::/EFI/OC/config.plist"],
                             capture_output=True, check=True).stdout
        doc = plistlib.loads(cfg)
        add = doc["NVRAM"]["Add"][GUID]
        cur = add.get("boot-args", "keepsyms=1")
        # csr-active-config is NOT written here: the pod's working flow disables SIP and
        # authenticated-root with `csrutil` inside Recovery (Phase A), which persists in NVRAM
        # (the pflash vars file). Writing 0x87f into the boot.img NVRAM Add made the installed
        # system hang at boot (measured on the pod).
        if "amfi_get_out_of_my_way=1" not in cur.split():
            cur = (cur + " amfi_get_out_of_my_way=1").strip()
        add["boot-args"] = cur
        if picker:
            b = doc["Misc"]["Boot"]
            b["PickerMode"] = "Builtin"
            b["ShowPicker"] = True
            b["HideAuxiliary"] = False
            b["Timeout"] = 120
        out = pathlib.Path(td) / "config.plist"
        out.write_bytes(plistlib.dumps(doc))
        subprocess.run(["mcopy", "-o", "-i", str(efi), str(out), "::/EFI/OC/config.plist"],
                       check=True)
        with open(img, "r+b") as f:
            f.seek(EFI_START * 512)
            f.write(efi.read_bytes())
    print("patched %s: boot-args=%r picker=%s" % (img, cur, picker))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

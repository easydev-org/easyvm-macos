#!/usr/bin/env python3
"""Fetch a self-contained pyfsapfs wheel from PyPI and unpack it into a directory.

Why: Ubuntu 24.04 ships python3-fsapfs 20201107, whose bundled libcaes cannot initialize an
OpenSSL 3.0 cipher context ("libcaes_context_initialize: unable to set padding in context"),
so `pyfsapfs.open()` fails on APFS containers with an encrypted key bag.  The PyPI project
`libfsapfs-python` publishes manylinux wheels that statically link a current libfsapfs/libcaes
(they only need libc), and there is a wheel for every CPython 3.10..3.14.

This helper picks the wheel matching the running Python and unpacking it to `--out`; then
`PYTHONPATH=<out> python3 scripts/extract-macos-boot.py ...` uses it instead of the distro one.
No pip required (plain urllib + zipfile).

Usage:
  scripts/fetch-pyfsapfs-wheel.py --out DIR
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.request
import zipfile

PROJECT = "libfsapfs-python"
API = f"https://pypi.org/pypi/{PROJECT}/json"


def pick_wheel(meta: dict, tag: str) -> dict:
    best = None
    for ver, files in meta["releases"].items():
        for f in files:
            fn = f["filename"]
            if fn.endswith(".whl") and f"-{tag}-" in fn and "manylinux" in fn and "x86_64" in fn:
                # prefer the newest release (versions are date-like YYYYMMDD)
                if best is None or ver > best["_ver"]:
                    best = dict(f, _ver=ver)
    if best is None:
        raise SystemExit(f"no {tag} manylinux x86_64 wheel in {PROJECT}")
    return best


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", required=True, help="directory to unpack the wheel into")
    args = p.parse_args()

    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    with urllib.request.urlopen(API, timeout=60) as r:
        meta = json.loads(r.read().decode())
    w = pick_wheel(meta, tag)
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    whl = out / w["filename"]
    print(f"downloading {w['filename']} ({w['size']} bytes) for {tag}", flush=True)
    with urllib.request.urlopen(w["url"], timeout=300) as r:
        whl.write_bytes(r.read())
    with zipfile.ZipFile(whl) as z:
        z.extractall(out)
    whl.unlink()
    sos = list(out.glob("pyfsapfs*.so"))
    if not sos:
        raise SystemExit(f"wheel {w['filename']} had no pyfsapfs*.so")
    print("unpacked", sos[0].name, "into", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

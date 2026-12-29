#!/usr/bin/env python3
"""Extract what an OpenCore-less boot needs from a macOS disk image.

The xnu-loader (easy-hypervisor `feat/rust-macos-loader`, loader/macos-xnu) boots a macOS 14
disk without OpenCore when it is given, on its ESP:

  /EFI/BOOT/BOOTX64.EFI   xnu-loader.efi
  /EFI/BOOT/kernel        Preboot/.../BootKernelExtensions.kc
  /EFI/BOOT/arv_root_hash Preboot/.../OS.dmg.root_hash
  /EFI/BOOT/arv_manifest  Preboot/.../OS.dmg.root_hash.x86legacyap.im4m
  /EFI/BOOT/boot-args.txt root-snapshot-name=... boot-uuid=... apfs-preboot-uuid=...
                          associated-volume-group=...

This script reads a raw macOS disk image (e.g. `macos14-slim`), pulls those files out of the APFS
Preboot volume and prints/writes the boot-args line.  It only READS the disk: the APFS partition
is copied out as a sparse scratch file (the container has to start at offset 0 for pyfsapfs),
which is removed again unless --keep-apfs is given.

Requires: python3-fsapfs (Ubuntu universe, package `python3-fsapfs`).

Usage:
  scripts/extract-macos-boot.py <disk.raw> --out <dir>
  # writes <dir>/BootKernelExtensions.kc, <dir>/arv_root_hash, <dir>/arv_manifest,
  #        <dir>/boot-args.txt, <dir>/volumes.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import uuid

SECTOR = 512
ESP_TYPE = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")
SNAP_RE = re.compile(rb"com\.apple\.os\.update-[0-9a-fA-F]{64}")


def find_apfs_partition(img: str) -> tuple[int, int]:
    """Return (offset, length) in bytes of the APFS partition from the GPT."""
    with open(img, "rb") as f:
        f.seek(SECTOR)
        hdr = f.read(92)
        sig, _rev, _hsz, _crc, _res, _cur, _bak, _first, _last, _guid, pe_lba, npe, psz, _pcrc = (
            struct.unpack("<8sIIIIQQQQ16sQIII", hdr)
        )
        if sig != b"EFI PART":
            raise SystemExit(f"{img}: no GPT header at LBA 1")
        f.seek(pe_lba * SECTOR)
        parts = []
        for _ in range(npe):
            e = f.read(psz)
            if len(e) < 128 or e[:16] == b"\0" * 16:
                continue
            tguid = e[:16]
            if tguid == ESP_TYPE:
                continue
            first, last = struct.unpack("<QQ", e[32:48])
            parts.append((first, last, e[56:128].decode("utf-16le").rstrip("\0")))
    if not parts:
        raise SystemExit(f"{img}: no non-ESP partition in the GPT")
    first, last, name = parts[0]
    return first * SECTOR, (last - first + 1) * SECTOR


def extract_sparse(img: str, off: int, length: int, dest: str) -> None:
    """Copy [off, off+length) to dest, seeking over all-zero chunks (the disk is sparse)."""
    chunk = 16 * 1024 * 1024
    zero = bytes(chunk)
    with open(img, "rb") as src, open(dest, "wb") as out:
        src.seek(off)
        out.truncate(length)
        pos = 0
        while pos < length:
            n = min(chunk, length - pos)
            b = src.read(n)
            if len(b) != n:
                raise SystemExit(f"{img}: short read at {off + pos}")
            if b == zero[:n]:
                out.seek(pos + n)
            else:
                out.seek(pos)
                out.write(b)
            pos += n


class _Slice:
    """A file-like read-only view of [off, off+length) of a disk image.

    pyfsapfs.open_file_object() accepts any object with read/seek, so the APFS partition can be
    read in place; copying it to a scratch file first took ~2 minutes and 128 GiB of sparse space
    (and filled small runners).
    """

    def __init__(self, f, off: int, length: int):
        self.f = f
        self.off = off
        self.length = length
        self.pos = 0

    def seek(self, p: int, whence: int = 0) -> int:
        if whence == 0:
            self.pos = p
        elif whence == 1:
            self.pos += p
        elif whence == 2:
            self.pos = self.length + p
        return self.pos

    def tell(self) -> int:
        return self.pos

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.length - self.pos
        n = max(0, min(n, self.length - self.pos))
        self.f.seek(self.off + self.pos)
        b = self.f.read(n)
        self.pos += len(b)
        return b

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True


def walk(fe, path, depth=0, max_depth=8):
    """Yield (path, file_entry) for every file under fe."""
    try:
        n = fe.get_number_of_sub_file_entries()
    except Exception:
        return
    if n == 0:
        yield path, fe
        return
    if depth > max_depth:
        return
    for i in range(n):
        try:
            c = fe.sub_file_entries[i]
        except Exception:
            break
        yield from walk(c, path + "/" + c.get_name(), depth + 1, max_depth)


def find_volume(container, name: str):
    for v in container.volumes:
        try:
            if v.get_name() == name:
                return v
        except Exception:
            pass
    raise SystemExit(f"volume {name!r} not found")


def read_entry(fe) -> bytes:
    data = fe.read()
    if not isinstance(data, (bytes, bytearray)):
        raise SystemExit("fsapfs: entry.read() returned no bytes")
    return bytes(data)


def find_snapshot_name(img: str, off: int, length: int, scan_bytes: int) -> str | None:
    """The sealed root snapshot name `com.apple.os.update-<hash>` lives in the APFS metadata.

    Scanning the first few GiB of the partition finds it (measured on macos14-slim: ~1.9 GiB into
    the partition); fall back to the whole partition only if needed.
    """
    limit = min(length, scan_bytes)
    with open(img, "rb") as f:
        f.seek(off)
        pos = 0
        prev = b""
        while pos < limit:
            b = f.read(min(16 * 1024 * 1024, limit - pos))
            if not b:
                break
            m = SNAP_RE.search(prev + b)
            if m:
                return m.group(0).decode()
            prev = b[-80:]
            pos += len(b)
    if limit < length:
        with open(img, "rb") as f:
            f.seek(off + limit)
            prev = b""
            while True:
                b = f.read(16 * 1024 * 1024)
                if not b:
                    break
                m = SNAP_RE.search(prev + b)
                if m:
                    return m.group(0).decode()
                prev = b[-80:]
    return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("disk", help="raw macOS disk image (e.g. macos14-slim.raw)")
    p.add_argument("--out", required=True, help="directory to write the extracted files into")
    p.add_argument("--keep-apfs", action="store_true", help="keep the extracted APFS partition copy")
    p.add_argument("--scan-gib", type=int, default=8, help="how much of the partition to scan for the snapshot name")
    args = p.parse_args()

    try:
        import pyfsapfs
    except ImportError:
        sys.stderr.write("python3-fsapfs is required: apt-get install -y python3-fsapfs\n")
        return 2

    off, length = find_apfs_partition(args.disk)
    print(f"APFS partition: offset {off} length {length} ({length / 1024**3:.1f} GiB)")
    os.makedirs(args.out, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="apfs-")
    apfs = os.path.join(tmp, "apfs.raw")
    disk_f = open(args.disk, "rb", buffering=0)
    try:
        # Read the partition in place (no 128 GiB scratch copy): open_file_object() takes any
        # object with read/seek. --keep-apfs still materializes a sparse copy for inspection.
        if args.keep_apfs:
            print("extracting APFS partition to a sparse scratch file ...", flush=True)
            extract_sparse(args.disk, off, length, apfs)
            container = pyfsapfs.open(apfs)
        else:
            try:
                container = pyfsapfs.open_file_object(_Slice(disk_f, off, length))
            except OSError as e:
                # Ubuntu 24.04's python3-fsapfs (20201107) cannot initialize its libcaes cipher
                # with OpenSSL 3.0: "libcaes_context_initialize: unable to set padding in context".
                # The PyPI libfsapfs-python wheel bundles a current libfsapfs/libcaes and works.
                raise SystemExit(
                    f"pyfsapfs could not open the APFS container: {e}\n"
                    "If this is Ubuntu 24.04's python3-fsapfs 20201107 with OpenSSL 3, install the\n"
                    "self-contained PyPI wheel instead:\n"
                    "  pip install --target <dir> libfsapfs-python   # or: pip install libfsapfs-python\n"
                    "  PYTHONPATH=<dir> python3 scripts/extract-macos-boot.py ...\n"
                    "(the wheel ships pyfsapfs.cpython-312-x86_64-linux-gnu.so; it links only libc)"
                )
        names = []
        for v in container.volumes:
            try:
                names.append(v.get_name())
            except Exception:
                names.append("?")
        print("volumes:", names)

        preboot = find_volume(container, "Preboot")
        data = find_volume(container, "Macintosh HD - Data")
        system = find_volume(container, "Macintosh HD")
        preboot_uuid = str(preboot.get_identifier())
        data_uuid = str(data.get_identifier())
        system_uuid = str(system.get_identifier())
        # The APFS volume GROUP uuid is the Data volume's uuid (measured: libignition's
        # "volume group uuid" equals the Data volume uuid; the Preboot uuid is a different one).
        # UPPERCASE is required: XNU's lookup_boot_device compares the /chosen UUID against the
        # APFS volume-group UUID string case-sensitively ("Failed to find an AppleAPFSVolume
        # matching 75dba82b-... as a volume or volume group" -> apfs_boot_util SIGABRT when
        # lowercase is passed; measured on macos14-slim).
        volgroup_uuid = data_uuid.upper()

        root = preboot.get_root_directory()
        entries = list(walk(root, ""))
        kc_candidates = [(path, fe) for path, fe in entries if path.endswith("BootKernelExtensions.kc")]
        if not kc_candidates:
            raise SystemExit("no BootKernelExtensions.kc under the Preboot volume")
        # Prefer the largest (the real collection; the .im4m manifests are ~3.6 KB and end in .im4m).
        kc_path, kc_fe = max(kc_candidates, key=lambda x: x[1].get_size())
        print(f"BootKernelExtensions.kc: {kc_path} ({kc_fe.get_size()} bytes)")
        kc = read_entry(kc_fe)
        open(os.path.join(args.out, "BootKernelExtensions.kc"), "wb").write(kc)
        print("  md5", hashlib.md5(kc).hexdigest())

        arv_hash = arv_manifest = None
        for path, fe in entries:
            base = path.rsplit("/", 1)[-1]
            if base == "OS.dmg.root_hash":
                arv_hash = read_entry(fe)
            elif base == "OS.dmg.root_hash.x86legacyap.im4m":
                arv_manifest = read_entry(fe)
        if arv_hash is None or arv_manifest is None:
            raise SystemExit("Preboot: OS.dmg.root_hash / OS.dmg.root_hash.x86legacyap.im4m not found")
        open(os.path.join(args.out, "arv_root_hash"), "wb").write(arv_hash)
        open(os.path.join(args.out, "arv_manifest"), "wb").write(arv_manifest)
        print(f"arv_root_hash {len(arv_hash)} bytes, arv_manifest {len(arv_manifest)} bytes")

        # The sealed snapshot name is in the APFS metadata; scan the partition for it.
        snap = find_snapshot_name(args.disk, off, length, args.scan_gib * 1024**3)
        if snap is None:
            raise SystemExit(f"no com.apple.os.update-<hash> snapshot name in the first {args.scan_gib} GiB")
        print("root snapshot:", snap)

        boot_args = (
            "-v debug=0x219 -nogzalloc_mode keepsyms=1 serial=3 gopconsole=1 "
            f"root-snapshot-name={snap} "
            f"boot-uuid={volgroup_uuid} "
            f"apfs-preboot-uuid={volgroup_uuid} "
            f"associated-volume-group={volgroup_uuid}"
        )
        open(os.path.join(args.out, "boot-args.txt"), "w").write(boot_args)
        meta = {
            "preboot_uuid": preboot_uuid,
            "data_uuid": data_uuid,
            "system_uuid": system_uuid,
            "volgroup_uuid": volgroup_uuid,
            "root_snapshot": snap,
            "kc_md5": hashlib.md5(kc).hexdigest(),
            "kc_bytes": len(kc),
            "boot_args": boot_args,
        }
        open(os.path.join(args.out, "volumes.json"), "w").write(json.dumps(meta, indent=2) + "\n")
        print("boot-args.txt:", boot_args)
        print("wrote", args.out)
    finally:
        try:
            disk_f.close()
        except Exception:
            pass
        if args.keep_apfs:
            print("kept", apfs)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

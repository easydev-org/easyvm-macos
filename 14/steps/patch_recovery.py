#!/usr/bin/env python3
"""Patch a macOS Recovery DMG so it boots OUR script instead of Recovery's own menu.

= WHAT IT CHANGES, AND WHY THOSE TWO BYTES =============================================

A Recovery image boots a shell script, `rc.cdrom.sh`, out of its BaseSystem. That script's FIRST block
is a comment header, and the very last thing that block's own path leads to is
`/usr/libexec/recoveryosd`, which draws the "Reinstall macOS / Disk Utility / ..." menu.

This tool replaces both:

    rc.cdrom.sh's comment block   ->  one line that fetches a script over HTTP and runs it
    the string /usr/libexec/recoveryosd  ->  /private/etc/rc.cdrom.sh

After the patch Recovery runs our script at the exact moment it would have drawn its menu, so the
menu never appears and nothing has to be clicked. THAT is what makes this install unattended, and it
is why the previous approach's conclusion - "Recovery cannot be injected into" - was half right: the
read-only signed system volume cannot be modified, but the BOOT SCRIPT lives in a compressed block of
the DMG, and that block is writable.

= THE REPLACEMENT MUST BE THE SAME LENGTH ===============================================

Both targets live inside a zlib-compressed run of the DMG's data fork. The run is described by its
compressed length in the trailer, and the trailer is not being rewritten - so the replacement text is
padded to the ORIGINAL's exact length, and the recompressed run must fit in its original slot. Every
step is checked; a patch that cannot be verified byte-for-byte is refused, because a half-patched
Recovery still boots and still looks normal, which is the worst possible failure.

= IT IS A LIBRARY AND A COMMAND ========================================================

`patch_image(path, url)` is what the install stage calls; `python3 patch_recovery.py <dmg> <url>` is
for a human reproducing a patch by hand.
"""

from __future__ import annotations

import plistlib
import struct
import sys
import zlib

UDRW = 0x00000001
UDZO = 0x80000005

# VERBATIM FROM THE SONOMA RECOVERY IMAGE'S rc.cdrom.sh. It is a comment block, which is what makes it
# replaceable by another comment-shaped block of the same length.
SCRIPT_ORIGINAL = b'''#
# launchd passes the "boot mode" to us, if one is set for this boot
#
# in certain boot modes, we tell diskarbitrationd not to automatically
# mount any other volumes. This has to happen here, before launchd
# starts all the daemons, so we can be sure it is set before diskarbitrationd
# starts up.
'''

RECOVERY_ORIGINAL = b"/usr/libexec/recoveryosd"
RECOVERY_REPLACEMENT = b"/private/etc/rc.cdrom.sh"


def _be32(d: bytes, o: int) -> int:
    return struct.unpack_from(">I", d, o)[0]


def _be64(d: bytes, o: int) -> int:
    return struct.unpack_from(">Q", d, o)[0]


def _find_all(d: bytes, n: bytes):
    start = 0
    while True:
        o = d.find(n, start)
        if o < 0:
            return
        yield o
        start = o + 1


def bootstrap_line(share_url: str) -> bytes:
    """The one line that replaces rc.cdrom.sh's header: fetch our script and `exec` it.

    = `exec`, NOT `sh`. THIS IS THE WHOLE DIFFERENCE, AND IT WAS MEASURED ON A BOOTED IMAGE ====

    MEASURED through Recovery's own Terminal on this very image:

      * the UNPATCHED recovery.dmg boots to the Recovery menu (Restore / Reinstall / Safari /
        Disk Utility) in about five minutes.
      * the PATCHED image, with a bootstrap of the form `... && sh /tmp/m14.sh; ...`, FREEZES on the
        Apple logo at ~25% of the boot bar and never reaches the menu.

    The patch rewrites `rc.cdrom.sh`, and `rc.cdrom.sh` is what launchd runs as the
    `com.apple.recoveryosd` job. A `sh /tmp/m14.sh` that runs and RETURNS lets rc.cdrom.sh CONTINUE
    down its own boot sequence - `mount -u /`, rc.prelogindata, bs-early-tasks and the rest - from a
    process that launchd started as the UI job, and that continuation is what hangs.

    dockur/macos does not have this problem because its bootstrap is `... && exec launch.sh`: the
    `exec` REPLACES the rc.cdrom.sh process outright, so the rest of rc.cdrom.sh never runs and the
    UI job is simply our script now. This line does the same: retry the fetch (the network is not up
    in the first second), and on success `exec sh /tmp/m14.sh` so our launch.sh owns the process and
    runs the install to the reboot. There is no fallback on purpose - a fetch that never succeeds
    leaves the job dead, which is the same outcome dockur accepts and is far better than a wedged
    half-boot.
    """
    body = ("n=0;while [ $n -lt 200 ];do "
            "curl -fsS -m5 '%s/m14-launch.sh' -o /tmp/m14.sh&&exec sh /tmp/m14.sh;"
            "n=$((n+1));sleep 3;done\n" % share_url.rstrip("/")).encode()
    if len(body) + 2 > len(SCRIPT_ORIGINAL):
        raise ValueError("bootstrap is %d bytes, the block only holds %d"
                         % (len(body), len(SCRIPT_ORIGINAL) - 2))
    pad = len(SCRIPT_ORIGINAL) - len(body)
    return body + b"#" + b" " * (pad - 2) + b"\n"


def patch_image(path: str, share_url: str) -> None:
    """Patch `path` in place so Recovery runs a script fetched from `share_url`. Raises on any doubt."""
    repl = bootstrap_line(share_url)
    assert len(repl) == len(SCRIPT_ORIGINAL)
    assert len(RECOVERY_REPLACEMENT) == len(RECOVERY_ORIGINAL)
    patches = (
        ("rc.cdrom.sh bootstrap", SCRIPT_ORIGINAL, repl),
        ("recoveryosd launch path", RECOVERY_ORIGINAL, RECOVERY_REPLACEMENT),
    )

    with open(path, "r+b") as img:
        img.seek(0, 2)
        size = img.tell()
        if size < 512:
            raise ValueError("not a DMG: only %d bytes" % size)
        img.seek(size - 512)
        koly = img.read(512)
        if koly[:4] != b"koly":
            raise ValueError("no UDIF koly trailer: not a DMG image")

        data_fork = _be64(koly, 24)
        xml_off = _be64(koly, 216)
        xml_len = _be64(koly, 224)
        img.seek(xml_off)
        plist = plistlib.loads(img.read(xml_len))

        matches = {name: [] for name, _, _ in patches}
        chunks = {}

        for bi, blkx in enumerate(plist["resource-fork"]["blkx"]):
            mish = blkx["Data"]
            if mish[:4] != b"mish":
                continue
            data_off = _be64(mish, 24)
            for ri in range((len(mish) - 204) // 40):
                e = 204 + ri * 40
                run_type = _be32(mish, e)
                if run_type not in (UDRW, UDZO):
                    continue
                sectors = _be64(mish, e + 16)
                coff = _be64(mish, e + 24)
                clen = _be64(mish, e + 32)
                poff = data_fork + data_off + coff
                img.seek(poff)
                stored = img.read(clen)
                if len(stored) != clen:
                    raise ValueError("short read in chunk %d/%d" % (bi, ri))
                decoded = stored if run_type == UDRW else zlib.decompress(stored)
                if len(decoded) != sectors * 512:
                    raise ValueError("chunk %d/%d size mismatch" % (bi, ri))
                key = (bi, ri)
                found = False
                for name, original, _ in patches:
                    for o in _find_all(decoded, original):
                        matches[name].append((key, o))
                        found = True
                if found:
                    chunks[key] = dict(run_type=run_type, sectors=sectors,
                                       poff=poff, clen=clen, decoded=decoded)

        for name, _, _ in patches:
            if len(matches[name]) != 1:
                raise ValueError("expected exactly one %s, found %d"
                                 % (name, len(matches[name])))

        for key, ch in chunks.items():
            patched = bytearray(ch["decoded"])
            for name, original, replacement in patches:
                for mk, o in matches[name]:
                    if mk != key:
                        continue
                    end = o + len(original)
                    if bytes(patched[o:end]) != original:
                        raise ValueError("%s moved before patching" % name)
                    patched[o:end] = replacement
            patched = bytes(patched)
            if len(patched) != len(ch["decoded"]):
                raise ValueError("patched chunk changed logical size")
            if ch["run_type"] == UDRW:
                stored = patched
                if len(stored) != ch["clen"]:
                    raise ValueError("raw chunk changed physical size")
            else:
                compressed = zlib.compress(patched, 9)
                if len(compressed) > ch["clen"]:
                    raise ValueError("chunk %d/%d grew from %d to %d compressed bytes"
                                     % (key[0], key[1], ch["clen"], len(compressed)))
                stored = compressed + b"\0" * (ch["clen"] - len(compressed))
            img.seek(ch["poff"])
            img.write(stored)

        img.flush()

        # VERIFY: decode each patched run again and check the replacement is there and the original
        # is gone. A patch that cannot be read back is not a patch.
        for key, ch in chunks.items():
            img.seek(ch["poff"])
            stored = img.read(ch["clen"])
            if len(stored) != ch["clen"]:
                raise ValueError("short read while verifying chunk %d/%d" % key)
            verified = stored if ch["run_type"] == UDRW else zlib.decompress(stored)
            if len(verified) != ch["sectors"] * 512:
                raise ValueError("patched chunk %d/%d failed logical-size verification" % key)
            for name, original, replacement in patches:
                for mk, o in matches[name]:
                    if mk != key:
                        continue
                    if verified[o:o + len(replacement)] != replacement:
                        raise ValueError("patched %s failed byte verification" % name)
                    if original in verified:
                        raise ValueError("original %s remains after patching" % name)


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: %s <recovery.dmg> <share-base-url>" % sys.argv[0], file=sys.stderr)
        return 2
    try:
        patch_image(sys.argv[1], sys.argv[2])
    except Exception as exc:  # noqa: BLE001 - the message is the product
        print("patch failed: %s" % exc, file=sys.stderr)
        return 1
    print("patched %s to fetch %s/m14-launch.sh" % (sys.argv[1], sys.argv[2].rstrip("/")))
    return 0


if __name__ == "__main__":
    sys.exit(main())

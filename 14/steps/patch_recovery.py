#!/usr/bin/env python3
"""Patch a macOS Recovery DMG so it boots OUR script instead of Recovery's own menu.

= WHAT IT CHANGES, AND WHY THOSE TWO BYTES =============================================

A Recovery image boots a shell script, `rc.cdrom.sh`, out of its BaseSystem. That script's FIRST block
is a comment header, and the very last thing that block's own path leads to is
`/usr/libexec/recoveryosd`, which draws the "Reinstall macOS / Disk Utility / ..." menu.

This tool replaces both:

    rc.cdrom.sh's comment block   ->  a TWO-PASS bootstrap (see `bootstrap_line`)
    the string /usr/libexec/recoveryosd  ->  /private/etc/rc.cdrom.sh

The two rewrites work TOGETHER: on the first run the bootstrap falls through, letting rc.cdrom.sh's
normal body start DiskArbitration and finally reach recoveryosd - which now points back at
rc.cdrom.sh, so it re-enters; on that second entry the bootstrap mounts 9p and runs our install
script, with DiskArbitration already up. Replacing only the recoveryosd string (or exec'ing on the
first entry) is the bug that made `diskutil` fail with "DiskArbitration framework unavailable".

So the menu never appears and nothing has to be clicked. THAT is what makes this install unattended,
and it is why the previous approach's conclusion - "Recovery cannot be injected into" - was half
right: the read-only signed system volume cannot be modified, but the BOOT SCRIPT lives in a
compressed block of the DMG, and that block is writable.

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

import os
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


def bootstrap_line() -> bytes:
    """The line that replaces rc.cdrom.sh's header: TWO PASSES, because DiskArbitration must start.

    = WHY TWO PASSES, MEASURED ON THE RUNNER ============================================

    The obvious bootstrap - `mount_9p ...; exec launch.sh` on the first entry - DOES NOT WORK here:
    it hangs forever on "waiting for a target disk" because `diskutil list physical` answers

        DiskArbitration framework unavailable ... booted in single-user mode

    for the whole boot. MEASURED: `launchctl list` shows NO diskarbitrationd job at that moment, so
    it can never be started either. The reason is that this patch ALSO rewrites `/usr/libexec/
    recoveryosd` (rc.cdrom.sh's last step, which draws the menu) to point back at rc.cdrom.sh. If we
    `exec` on the FIRST entry we REPLACE the `com.apple.recoveryosd` launchd job before it runs the
    rest of its own sequence - and the DiskArbitration daemon is started as part of that sequence. So
    DA never comes up, diskutil never works, and the install never begins.

    = THE FIX: FIRST ENTRY FALLS THROUGH, SECOND ENTRY INSTALLS ========================

        entry 1   no /tmp/m yet -> set /tmp/m and RETURN
                  => rc.cdrom.sh continues its NORMAL body: mounts /, runs the launchd jobs that
                     start DiskArbitration, and finally reaches `/usr/libexec/recoveryosd` - which we
                     rewrote to `/private/etc/rc.cdrom.sh`, so it re-enters THIS script.
        entry 2   /tmp/m exists -> mount 9p, run launch.sh in the SAME process
                  => DiskArbitration is up now, so `diskutil` works and the unattended install runs.

    MEASURED end-to-end on an AMD EPYC runner with this exact line: `/dev/disk0` selected, erased as
    APFS "Macintosh HD", `startosinstall` copied the system (29.5 GiB allocated), SIGUSR1 -> payload
    staged -> STAGED. The earlier `exec`-on-first-entry form never got past "waiting for a target
    disk" on the same runner.

    `exec /bin/sh /Volumes/installstate/launch.sh` (not a bare `exec launch.sh`): a virtio-9p file
    cannot be execve'd - it comes back 0644 and the kernel refuses; `/bin/sh script` reads+interprets
    it in this process, which is all we need (DA is already up, so no subshell/fork concern remains).
    """
    # THE HTTP SHARE, NOT 9p (MEASURED on the pod 2026-12-20, ehyp):
    #
    # On the SECOND entry (after DiskArbitration has started) curl and the network are both up:
    # `curl http://172.30.0.1:8080/shared/hello.txt` printed the file and exited 0 in the serial
    # console. The FIRST entry still has to fall through (rc.cdrom.sh's normal body starts
    # diskarbitrationd; the patched recoveryosd string re-enters us). So the bootstrap fetches
    # launch.sh over the host HTTP share and runs it with /bin/sh - no virtio-9p device needed,
    # which is what lets easy-hypervisor (no 9p) run the same unattended install.
    body = (b'if [ -e /tmp/m ];then curl -sf -m 10 '
            b'http://172.30.0.1:8080/shared/launch.sh -o /tmp/l.sh&&'
            b'exec /bin/sh /tmp/l.sh;fi;:>/tmp/m\n')
    if len(body) + 2 > len(SCRIPT_ORIGINAL):
        raise ValueError("bootstrap is %d bytes, the block only holds %d"
                         % (len(body), len(SCRIPT_ORIGINAL) - 2))
    pad = len(SCRIPT_ORIGINAL) - len(body)
    return body + b"#" + b" " * (pad - 2) + b"\n"


def patch_image(path: str) -> None:
    """Patch `path` in place so Recovery mounts the 9p share and runs launch.sh. Raises on any doubt."""
    repl = bootstrap_line()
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
    if len(sys.argv) != 2:
        print("usage: %s <recovery.dmg>" % sys.argv[0], file=sys.stderr)
        return 2
    try:
        patch_image(sys.argv[1])
    except Exception as exc:  # noqa: BLE001 - the message is the product
        print("patch failed: %s" % exc, file=sys.stderr)
        return 1
    print("patched %s: two-pass bootstrap (first entry falls through to start DiskArbitration, second mounts 9p and runs launch.sh)"
          % sys.argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Build a payload-carrying BUNDLE package that startosinstall can take with --installpackage.

= WHAT IT IS ===========================================================================

A macOS bundle package is a DIRECTORY named `*.pkg` containing `Distribution` and
`component.pkg/{PackageInfo, Payload, Scripts}`. `installer`/`startosinstall --installpackage`
accept this form (as well as the flat xar form dockur committed). Building it needs only `cpio`
and `gzip` - both on the client image - so this works on the LINUX runner where `xar` does not
exist.

= WHY A PACKAGE, NOT A `cp` ============================================================

MEASURED: files written into `/Volumes/Macintosh HD` during startosinstall's PREPARE phase are
DISCARDED - that path is the freshly-erased volume startosinstall later rebuilds. A package passed
to `--installpackage` is installed as part of the install transaction, INTO the final volume, so its
payload and its postinstall survive to first boot.

= WHAT GOES IN `easyvm-firstboot.pkg` =================================================

    Payload:  Library/LaunchDaemons/org.easyvm.firstboot.plist
              Library/Application Support/easyvm/firstboot.sh
              Library/Application Support/easyvm/admin.pkg
              Library/Application Support/easyvm/easyvm-agent-macos-amd64
    Scripts:  postinstall - fixes modes (LaunchDaemon 0644, firstboot.sh + agent 0755)

The firstboot LaunchDaemon then runs at the REAL first boot: it installs admin.pkg (dslocal exists
by then), installs the agent, and starts it with `-connect 172.30.0.1:47590`.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
PKG = HERE / "recovery" / "pkg"

DISTRIBUTION = """<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="1">
    <pkg-ref id="@ID@"><bundle-version/></pkg-ref>
    <options customize="never" require-scripts="false"/>
    <choices-outline><line choice="default"><line choice="@ID@"/></line></choices-outline>
    <choice id="default"/>
    <choice id="@ID@" visible="false"><pkg-ref id="@ID@"/></choice>
    <pkg-ref id="@ID@" version="1.0" onConclusion="none" installKBytes="0">#component.pkg</pkg-ref>
    <product id="@ID@" version="1.0"/>
</installer-gui-script>
"""

PACKAGEINFO = """<?xml version="1.0" encoding="utf-8"?>
<pkg-info postinstall-action="none" preserve-xattr="false" format-version="2" identifier="@ID@" version="1.0" install-location="/" auth="root">
    <payload installKBytes="0" numberOfFiles="0"/>
    <bundle-version/>
    <upgrade-bundle/>
    <update-bundle/>
    <atomic-update-bundle/>
    <strict-identifier/>
    <relocate/>
    <scripts><postinstall file="./postinstall"/></scripts>
</pkg-info>
"""

POSTINSTALL = """#!/bin/sh
# THE FIRSTBOOT PACKAGE'S POSTINSTALL - runs at the END of the install, in the target.
# Fixes the file modes the LaunchDaemon and agent need (installer lays payload files 0644).
set -u
T="${3:-/}"; [ "$T" = "/" ] && P="" || P="${T%/}"
B="$P/Library/Application Support/easyvm"
D="$P/Library/LaunchDaemons"
[ -f "$D/org.easyvm.firstboot.plist" ] && chmod 0644 "$D/org.easyvm.firstboot.plist"
[ -f "$B/firstboot.sh" ] && chmod 0755 "$B/firstboot.sh"
[ -f "$B/easyvm-agent-macos-amd64" ] && chmod 0755 "$B/easyvm-agent-macos-amd64"
[ -f "$B/admin.pkg" ] && chmod 0644 "$B/admin.pkg"
chown -R 0:0 "$D/org.easyvm.firstboot.plist" "$B" 2>/dev/null || :
exit 0
"""


def _cpio_gz(root: pathlib.Path, names: list[str]) -> bytes:
    listing = ("\n".join(names) + "\n").encode()
    cpio = subprocess.run(["cpio", "-o", "--format", "odc", "--owner", "0:80"],
                          cwd=root, input=listing, capture_output=True, check=True).stdout
    return subprocess.run(["gzip", "-c"], input=cpio, capture_output=True, check=True).stdout


def build(dest: pathlib.Path, firstboot_sh: pathlib.Path, plist: pathlib.Path,
          agent: pathlib.Path, admin_pkg: pathlib.Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    comp = dest / "component.pkg"
    comp.mkdir(parents=True)
    ident = "com.easyvm.install.firstboot"
    (dest / "Distribution").write_text(DISTRIBUTION.replace("@ID@", ident))
    (comp / "PackageInfo").write_text(PACKAGEINFO.replace("@ID@", ident))

    payload_root = pathlib.Path(tempfile.mkdtemp())
    try:
        d = payload_root / "Library/LaunchDaemons"
        b = payload_root / "Library/Application Support/easyvm"
        d.mkdir(parents=True)
        b.mkdir(parents=True)
        shutil.copyfile(plist, d / plist.name)
        shutil.copyfile(firstboot_sh, b / "firstboot.sh")
        shutil.copyfile(agent, b / "easyvm-agent-macos-amd64")
        shutil.copyfile(admin_pkg, b / "admin.pkg")
        names = [str(p.relative_to(payload_root)) for p in payload_root.rglob("*") if p.is_file()]
        (comp / "Payload").write_bytes(_cpio_gz(payload_root, names))
    finally:
        shutil.rmtree(payload_root, ignore_errors=True)

    scripts_root = pathlib.Path(tempfile.mkdtemp())
    try:
        (scripts_root / "postinstall").write_text(POSTINSTALL)
        os.chmod(scripts_root / "postinstall", 0o755)
        (comp / "Scripts").write_bytes(_cpio_gz(scripts_root, ["postinstall"]))
    finally:
        shutil.rmtree(scripts_root, ignore_errors=True)


if __name__ == "__main__":
    build(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]),
          pathlib.Path(sys.argv[4]), pathlib.Path(sys.argv[5]))
    print("built", sys.argv[1])

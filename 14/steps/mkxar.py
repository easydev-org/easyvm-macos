"""Build a FLAT xar firstboot .pkg using the real `xar` tool (installed by the workflow step).

= WHY ==================================================================================
The runner/client image has the Debian `xar` package available (`apt-get install -y xar`), and the
workflow installs it. So there is no reason to hand-roll the xar byte format (my hand-rolled writer
was accepted once then rejected with exit 13 - it was missing whatever `xar`/`pkgbuild` adds). This
shells out to real `xar`, exactly as dockur/macos's src/image.sh buildProductPackage does:

    xar --compression none -cf <dest> Distribution component.pkg

where `component.pkg/` is a DIRECTORY holding PackageInfo, Payload, Scripts. No Bom is needed (dockur's
runtime build omits it and `installer`/`startosinstall --installpackage` accept the result).

If `xar` is somehow missing, `build_firstboot_pkg` raises - it does NOT silently fall back, because a
package that startosinstall rejects (exit 13) is worse than a loud failure at build time.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent


def _cpio_gz(entries: list[tuple[str, bytes, int]], out: pathlib.Path) -> None:
    """gzip'd ODC cpio of (relpath, bytes, mode) - the shape macOS 'Payload'/'Scripts' use."""
    d = pathlib.Path(tempfile.mkdtemp())
    try:
        for rel, data, mode in entries:
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.chmod(p, mode)
        listing = subprocess.run(["find", ".", "-print"], cwd=d, capture_output=True, check=True).stdout
        cpio = subprocess.run(["cpio", "-o", "--format", "odc", "--owner", "0:80"],
                              cwd=d, input=listing, capture_output=True, check=True).stdout
        gz = subprocess.run(["gzip", "-c"], input=cpio, capture_output=True, check=True).stdout
        out.write_bytes(gz)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def build_firstboot_pkg(firstboot_sh: bytes, plist: bytes, agent: bytes,
                        admin_pkg: bytes, postinstall: bytes) -> bytes:
    """Return the bytes of a flat xar .pkg carrying the firstboot LaunchDaemon + agent + admin.pkg."""
    xar = shutil.which("xar")
    if not xar:
        raise RuntimeError("the `xar` tool is required to build the firstboot package "
                           "(apt-get install -y xar); refusing to emit a hand-rolled pkg that "
                           "startosinstall may reject with exit 13")
    cpio = shutil.which("cpio")
    if not cpio:
        raise RuntimeError("`cpio` is required to build the pkg Payload/Scripts")

    ident = "com.easyvm.install.firstboot"
    package_info = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<pkg-info postinstall-action="none" preserve-xattr="false" format-version="2" '
        'identifier="%s" version="1.0" install-location="/" auth="root">\n'
        '    <payload installKBytes="0" numberOfFiles="0"/>\n'
        '    <bundle-version/><upgrade-bundle/><update-bundle/><atomic-update-bundle/>\n'
        '    <strict-identifier/><relocate/>\n'
        '    <scripts><postinstall file="./postinstall"/></scripts>\n'
        '</pkg-info>\n' % ident
    )
    distribution = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<installer-gui-script minSpecVersion="1">\n'
        '    <pkg-ref id="%s"><bundle-version/></pkg-ref>\n'
        '    <options customize="never" require-scripts="false"/>\n'
        '    <choices-outline><line choice="default"><line choice="%s"/></line></choices-outline>\n'
        '    <choice id="default"/><choice id="%s" visible="false"><pkg-ref id="%s"/></choice>\n'
        '    <pkg-ref id="%s" version="1.0" onConclusion="none" installKBytes="0">#component.pkg</pkg-ref>\n'
        '    <product id="%s" version="1.0"/>\n'
        '</installer-gui-script>\n' % (ident, ident, ident, ident, ident, ident)
    )

    work = pathlib.Path(tempfile.mkdtemp())
    try:
        (work / "Distribution").write_text(distribution)
        comp = work / "component.pkg"
        comp.mkdir()
        (comp / "PackageInfo").write_text(package_info)
        _cpio_gz([
            ("./Library/LaunchDaemons/org.easyvm.firstboot.plist", plist, 0o644),
            ("./Library/Application Support/easyvm/firstboot.sh", firstboot_sh, 0o755),
            ("./Library/Application Support/easyvm/easyvm-agent-macos-amd64", agent, 0o755),
            ("./Library/Application Support/easyvm/admin.pkg", admin_pkg, 0o644),
        ], comp / "Payload")
        _cpio_gz([("./postinstall", postinstall, 0o755)], comp / "Scripts")

        dest = work / "out.pkg"
        # EXACTLY dockur's invocation: --compression none, Distribution + the component.pkg directory.
        subprocess.run([xar, "--compression", "none", "-cf", str(dest),
                        "Distribution", "component.pkg"], cwd=work, check=True,
                       capture_output=True)
        return dest.read_bytes()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    out = build_firstboot_pkg(open(sys.argv[1], "rb").read(), open(sys.argv[2], "rb").read(),
                              open(sys.argv[3], "rb").read(), open(sys.argv[4], "rb").read(),
                              open(sys.argv[5], "rb").read())
    open(sys.argv[6], "wb").write(out)
    print("wrote", sys.argv[6], len(out), "bytes")

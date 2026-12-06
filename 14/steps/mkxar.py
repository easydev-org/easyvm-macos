"""Minimal xar (flat .pkg) writer that mirrors dockur/macos's `xar --compression none` product build.

= THE EXACT SHAPE `installer` ACCEPTS (from dockur src/image.sh buildProductPackage) =====
    xar --compression none -cf dest Distribution component.pkg
where `component.pkg` is a real DIRECTORY holding PackageInfo (+ Payload, Scripts). `--compression
none` stores each file as application/octet-stream (NOT zlib). The TOC therefore has a nested tree:

    <file id=..><type>file</type><name>Distribution</name>...
    <file id=..><type>directory</type><name>component.pkg</name>
       <file ...><type>file</type><name>PackageInfo</name>...
       <file ...><type>file</type><name>Payload</name>...
       <file ...><type>file</type><name>Scripts</name>...
    </file>

CHECKSUM: heap[0:20] = sha1(compressed TOC). File <offset> is relative to the heap start.

This writer does exactly that: uncompressed entries, nested component.pkg directory, no Bom (dockur's
runtime build omits it and it installs). `installer`/`startosinstall --installpackage` accept this.
"""

from __future__ import annotations

import hashlib
import struct
import zlib


def _checksum_xml(alg: str, offset: int, size: int) -> str:
    return '  <checksum style="%s"><offset>%d</offset><size>%d</size></checksum>' % (alg, offset, size)


def _file_xml(fid: int, name: str, data: bytes, offset: int, style: str) -> str:
    stored = data  # uncompressed (--compression none)
    return (
        '  <file id="%d">\n'
        '   <data>\n'
        '    <length>%d</length>\n'
        '    <offset>%d</offset>\n'
        '    <size>%d</size>\n'
        '    <encoding style="%s"/>\n'
        '    <extracted-checksum style="sha1">%s</extracted-checksum>\n'
        '    <archived-checksum style="sha1">%s</archived-checksum>\n'
        '   </data>\n'
        '   <type>file</type>\n'
        '   <name>%s</name>\n'
        '  </file>\n'
        % (fid, len(stored), offset, len(data), style,
           hashlib.sha1(data).hexdigest(), hashlib.sha1(stored).hexdigest(), name)
    )


def build_product_pkg(distribution: bytes, component: dict[str, bytes]) -> bytes:
    """Build a flat .pkg xar: Distribution + component.pkg/{names} (uncompressed, nested)."""
    heap = bytearray(b"\0" * 20)  # sha1(toc) placeholder
    layout: list[tuple[str, bytes, int]] = []  # (name, data, offset)
    # Distribution first (dockur's order: Distribution, then component.pkg)
    off = len(heap); heap += distribution; layout.append(("Distribution", distribution, off))
    comp_offsets = {}
    for name, data in component.items():  # PackageInfo, Payload, Scripts
        o = len(heap); heap += data; comp_offsets[name] = (data, o)

    toc = ['<?xml version="1.0" encoding="UTF-8"?>', "<xar>", " <toc>",
           _checksum_xml("sha1", 0, 20)]
    fid = 10
    # Distribution
    d, o = layout[0][1], layout[0][2]
    toc.append(_file_xml(fid, "Distribution", d, o, "application/octet-stream")); fid += 1
    # component.pkg directory with nested files (children indented under the directory)
    toc.append('  <file id="%d">' % fid)
    toc.append('   <type>directory</type>')
    toc.append('   <name>component.pkg</name>')
    fid += 1
    for name in ("PackageInfo", "Payload", "Scripts"):
        if name not in comp_offsets:
            continue
        data, o = comp_offsets[name]
        # a child file block, indented under the directory (2 spaces deeper than top-level files)
        child = _file_xml(fid, name, data, o, "application/octet-stream")
        child = "\n".join(("  " + ln) if ln.strip() else ln for ln in child.split("\n"))
        toc.append(child.rstrip("\n"))
        fid += 1
    toc.append('  </file>')
    toc.append(" </toc>")
    toc.append("</xar>")
    toc_xml = "\n".join(toc).encode()
    toc_z = zlib.compress(toc_xml, 9)
    heap[0:20] = hashlib.sha1(toc_z).digest()

    # The 16-bit `size` field is the HEADER size (28), NOT the total archive size - MEASURED from
    # dockur's own package: its header says size=28 while the file is 4750 bytes. Total length is
    # implied by the file itself. (The first version wrongly put the total size here, which overflows
    # the 16-bit field for any package bigger than 64 KiB - e.g. the ~5 MiB agent.)
    header = struct.pack(">IHHQQI", 0x78617221, 28, 1, len(toc_z), len(toc_xml), 1)
    return header + toc_z + bytes(heap)


def _cpio_gz(entries: list[tuple[str, bytes, int]]) -> bytes:
    import subprocess, tempfile, os, pathlib, shutil
    d = pathlib.Path(tempfile.mkdtemp())
    try:
        for rel, data, mode in entries:
            p = d / rel; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data); os.chmod(p, mode)
        listing = subprocess.run(["find", ".", "-print"], cwd=d, capture_output=True, check=True).stdout
        cpio = subprocess.run(["cpio", "-o", "--format", "odc", "--owner", "0:80"],
                              cwd=d, input=listing, capture_output=True, check=True).stdout
        return subprocess.run(["gzip", "-c"], input=cpio, capture_output=True, check=True).stdout
    finally:
        shutil.rmtree(d, ignore_errors=True)


def build_firstboot_pkg(firstboot_sh: bytes, plist: bytes, agent: bytes,
                        admin_pkg: bytes, postinstall: bytes) -> bytes:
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
    payload = _cpio_gz([
        ("./Library/LaunchDaemons/org.easyvm.firstboot.plist", plist, 0o644),
        ("./Library/Application Support/easyvm/firstboot.sh", firstboot_sh, 0o755),
        ("./Library/Application Support/easyvm/easyvm-agent-macos-amd64", agent, 0o755),
        ("./Library/Application Support/easyvm/admin.pkg", admin_pkg, 0o644),
    ])
    scripts = _cpio_gz([("./postinstall", postinstall, 0o755)])
    return build_product_pkg(distribution.encode(),
                             {"PackageInfo": package_info.encode(),
                              "Payload": payload, "Scripts": scripts})


if __name__ == "__main__":
    import sys
    out = build_firstboot_pkg(open(sys.argv[1], "rb").read(), open(sys.argv[2], "rb").read(),
                              open(sys.argv[3], "rb").read(), open(sys.argv[4], "rb").read(),
                              open(sys.argv[5], "rb").read())
    open(sys.argv[6], "wb").write(out)
    print("wrote", sys.argv[6], len(out), "bytes")

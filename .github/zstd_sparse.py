#!/usr/bin/env python3
"""Decompress a zstd-compressed RAW disk image into a SPARSE file.

A macOS guest disk is 128 GB APPARENT but only ~29 GB has real data; `zstd -dc img.zst > img.raw`
writes the 128 GB of zeros DENSELY and exhausts the runner (MEASURED: 'No space left on device' at
~108 GB free). This streams the decompressed bytes and turns every all-zero chunk into a seek()
hole, so only the real blocks are written and the file keeps its 128 GB apparent size.

    zstd_sparse.py <in.zst> <out.raw>
"""
import os
import subprocess
import sys

src, dst = sys.argv[1], sys.argv[2]
CHUNK = 1 << 20
ZERO = b"\x00" * CHUNK

p = subprocess.Popen(["zstd", "-dc", src], stdout=subprocess.PIPE)
written = 0
holes = 0
with open(dst, "wb") as f:
    while True:
        chunk = p.stdout.read(CHUNK)
        if not chunk:
            break
        if chunk == ZERO:
            f.seek(len(chunk), os.SEEK_CUR)
            holes += len(chunk)
        else:
            f.write(chunk)
        written += len(chunk)
    f.truncate(written)  # keep the apparent length even if it ends in a hole
rc = p.wait()
print("wrote %d apparent bytes (%d bytes as holes); zstd rc=%d; allocated=%d"
      % (written, holes, rc, os.stat(dst).st_blocks * 512))
sys.exit(0 if rc == 0 else 1)

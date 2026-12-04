#!/usr/bin/env python3
"""Download Apple's recovery image with RESPONSE VALIDATION, because two failure shapes look alike.

= MEASURED, THREE DIFFERENT FAILURES ==================================================

  1  `curl <url>`                                   HTTP 200, then EOF after 1,048,576 bytes
  2  `Range: bytes=N-(N+4MiB-1)` x8                 each range also stops inside its first MiB
  3  the same range script run later                 `IncompleteRead(0 bytes read, 4194304 more)`

(1) and (2) are the CDN cutting a stream; (3) is the far more misleading one - a 206 was negotiated
and then ZERO bytes arrived, which a "read until EOF" loop records as a successful empty chunk.

SO EVERY CHUNK IS CHECKED FOR LENGTH BEFORE IT IS TRUSTED, and a zero-byte answer is retried with a
fresh connection instead of being written. That is the difference between a 753 MiB image and a
truncated one that boots to the Apple logo and stops.

= THE CONNECTION IS NOT PROXIED =======================================================

The download MUST NOT go through the cluster's egress proxy: that proxy returns at most 1 MiB per
response, which is exactly failure (1)'s shape and cost a whole debugging session. This unset happens
in the caller (see the workflow), and the check below refuses to run if a proxy is still visible -
because silently truncating at 1 MiB is the worst possible outcome for a boot image.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.error
import urllib.request

UA = "InternetRecovery/1.0"
CHUNK = 8 << 20
ATTEMPTS = 8


def fetch(url: str, tok: str, start: int, end: int) -> bytes:
    req = urllib.request.Request(url, headers={
        "Host": "oscdn.apple.com",
        "Connection": "close",
        "User-Agent": UA,
        "Cookie": "AssetToken=" + tok,
        "Range": "bytes=%d-%d" % (start, end),
    })
    with urllib.request.urlopen(req, timeout=180) as r:
        if r.status not in (200, 206):
            raise OSError("HTTP %d for range %d-%d" % (r.status, start, end))
        want = end - start + 1
        got = r.read(want)
        if len(got) != want:
            raise OSError("range %d-%d asked for %d bytes, got %d"
                          % (start, end, want, len(got)))
        return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    # WHY THIS REFUSES TO RUN BEHIND A PROXY: the egress proxy truncates every response at 1 MiB and
    # still says 200, so the download would "succeed" at 1 MiB of a 753 MiB file.
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        if os.environ.get(k):
            raise SystemExit("%s is set. Apple's CDN must be reached directly: the egress proxy "
                             "returns 1 MiB per response and the image is 753 MiB" % k)

    url = tok = ""
    for line in open(a.payload, encoding="utf-8", errors="replace"):
        if line.startswith("AU:"):
            url = line[3:].strip()
        elif line.startswith("AT:"):
            tok = line[3:].strip()
    if not url or not tok:
        raise SystemExit("%s has no AU:/AT: lines" % a.payload)

    req = urllib.request.Request(url, method="HEAD", headers={
        "Host": "oscdn.apple.com", "Connection": "close",
        "User-Agent": UA, "Cookie": "AssetToken=" + tok})
    with urllib.request.urlopen(req, timeout=60) as r:
        size = int(r.headers.get("Content-Length") or 0)
    if not size:
        raise SystemExit("the CDN answered no Content-Length")
    print("size: %d bytes (%.1f MiB)" % (size, size / 1048576.0), flush=True)

    part = a.out + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > size:
        os.unlink(part)
        have = 0
    print("resuming from %d" % have, flush=True)

    with open(part, "ab") as f:
        while have < size:
            end = min(have + CHUNK, size) - 1
            last = None
            for attempt in range(1, ATTEMPTS + 1):
                try:
                    blob = fetch(url, tok, have, end)
                    break
                except (OSError, urllib.error.URLError, TimeoutError) as e:
                    last = e
                    if attempt == ATTEMPTS:
                        raise SystemExit("range %d-%d failed %d times: %s"
                                         % (have, end, ATTEMPTS, last))
                    time.sleep(min(2 * attempt, 10))
            f.write(blob)
            f.flush()
            have += len(blob)
            if have % (64 << 20) < CHUNK:
                print("  %d MiB of %d (%.0f%%)" % (have >> 20, size >> 20,
                                                   100.0 * have / size), flush=True)

    if os.path.getsize(part) != size:
        raise SystemExit("downloaded %d, Apple said %d" % (os.path.getsize(part), size))
    os.replace(part, a.out)
    print("=== %s: %d bytes" % (a.out, size), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
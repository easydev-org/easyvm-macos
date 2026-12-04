#!/usr/bin/env python3
"""Ask Apple's osrecovery service for a macOS 14 (Sonoma) recovery image, and download it.

= WHY FROM APPLE AND NOT FROM A PACKAGE WE PUBLISHED =================================

`macos-recovery-sonoma` exists in our own registry, but it is a COPY of exactly this download. Going
to the source means the leg does not depend on a copy staying alive, and it is where a new release
has to come from anyway. The mechanism is Apple's own `InternetRecovery` client, and it is three
requests:

  1  GET  https://osrecovery.apple.com/            -> a `session=` value in a Set-Cookie header
  2  POST https://osrecovery.apple.com/InstallationPayload/RecoveryImage
         body: cid/sn/bid/k/fg/os as newline-delimited key=value
         -> space-delimited text naming a CDN URL and an expiring `AssetToken`
  3  GET  <that CDN URL> with `Cookie: AssetToken=...`  -> the .dmg

THE BOARD ID SELECTS THE CATALOGUE: Apple serves a different recovery image per Mac model, and each
macOS generation is reached through a model that shipped with it. For Sonoma that is
`Mac-827FAC58A8FDFA22` (dockur/macos maps it the same way; the value is Apple's, not theirs).

THE TOKEN EXPIRES - so the URL from step 2 is used immediately and never cached. A download that has
to resume starts by asking for a NEW session, because the old token will not authorize a range
request.

WHAT THIS FILE DOES NOT DO: it does not verify a sha256. Apple publishes none, and the only check
available is the CDN's Content-Length - which this records and enforces, because a truncated recovery
image is a guest that boots to the Apple logo and stops.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
import urllib.request

OSRECOVERY = "https://osrecovery.apple.com"
PAYLOAD = OSRECOVERY + "/InstallationPayload/RecoveryImage"
UA = "InternetRecovery/1.0"

# THE MODEL SELECTS THE RELEASE. Every value below is a Mac the corresponding release shipped on.
BOARDS = {
    "sonoma": "Mac-827FAC58A8FDFA22",
    "14": "Mac-827FAC58A8FDFA22",
    "sequoia": "Mac-937A206F2EE63C01",
    "15": "Mac-937A206F2EE63C01",
    "ventura": "Mac-4B682C642B45593E",
    "13": "Mac-4B682C642B45593E",
}


def _hex(n: int) -> str:
    """n HEXADECIMAL CHARACTERS, which is what Apple's client sends: cid=16, k=64, fg=64."""
    return "".join(secrets.choice("0123456789ABCDEF") for _ in range(n))


def session() -> str:
    """The recovery session cookie: Apple puts it in Set-Cookie on a plain GET."""
    req = urllib.request.Request(OSRECOVERY + "/", headers={
        "Host": "osrecovery.apple.com",
        "Connection": "close",
        "User-Agent": UA,
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        cookie = r.headers.get_all("Set-Cookie") or []
    for c in cookie:
        m = re.search(r"session=([^;]+)", c)
        if m:
            return m.group(1)
    raise SystemExit("Apple answered no recovery session; the service may be refusing this egress IP")


def payload(board: str, sess: str) -> tuple[str, str]:
    """Step 2: the CDN URL and its expiring AssetToken."""
    body = "\n".join([
        "cid=" + _hex(16),
        "sn=00000000000000000",  # an empty serial is what the reference client sends
        "bid=" + board,
        "k=" + _hex(64),
        "fg=" + _hex(64),
        "os=latest",
    ]).encode()
    req = urllib.request.Request(PAYLOAD, data=body, method="POST", headers={
        "Host": "osrecovery.apple.com",
        "Connection": "close",
        "User-Agent": UA,
        "Cookie": 'session="%s"' % sess,
        "Content-Type": "text/plain",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        text = r.read().decode("utf-8", "replace")

    # THE RESPONSE IS SPACE-DELIMITED KEY/VALUE TEXT, not JSON.
    fields = text.split()
    url = next((f for f in fields if "oscdn" in f and "dmg" in f), "")
    tok = next((f for f in fields if "expires" in f and "dmg" in f), "")
    if not url or not tok:
        raise SystemExit("Apple's payload answer did not name a dmg:\n" + text[:800])
    return url, tok


def download(url: str, tok: str, dest: str) -> int:
    """Step 3, and the Content-Length check that catches a truncated image."""
    req = urllib.request.Request(url, headers={
        "Host": "oscdn.apple.com",
        "Connection": "close",
        "User-Agent": UA,
        "Cookie": "AssetToken=" + tok,
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        expected = int(r.headers.get("Content-Length") or 0)
        print("  content-length: %d" % expected, flush=True)
        got = 0
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if got % (64 << 20) < (1 << 20):
                    print("  %d MiB of %d" % (got >> 20, expected >> 20), flush=True)
        if expected and got != expected:
            os.unlink(tmp)
            raise SystemExit("the image arrived as %d bytes, Apple said %d" % (got, expected))
        os.replace(tmp, dest)
        return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", default="sonoma")
    ap.add_argument("--out", default="recovery.dmg")
    a = ap.parse_args()

    board = BOARDS.get(a.release.lower())
    if not board:
        raise SystemExit("unknown release %r; known: %s"
                         % (a.release, ", ".join(sorted(BOARDS))))
    print("=== asking osrecovery for %s (board %s)" % (a.release, board), flush=True)
    sess = session()
    print("  session acquired", flush=True)
    url, tok = payload(board, sess)
    print("  payload: %s" % url.split("?")[0], flush=True)
    n = download(url, tok, a.out)
    print("=== %s: %d bytes (%.1f MiB)" % (a.out, n, n / 1048576.0), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
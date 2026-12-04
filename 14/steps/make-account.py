#!/usr/bin/env python3
"""Build the three small files Recovery needs, from the account the leg was given.

= WHY THESE ARE BUILT ON THE HOST, NOT IN RECOVERY =====================================

The admin account's password hash is PBKDF2-SHA512 over a random salt. macOS Recovery has no Python
and no `openssl dgst -pbkdf2`; it has a bare `sh`, `curl` and `PlistBuddy`. So the record is built
here, where there IS a Python, and fetched by the Recovery script as one more file on the share -
the same way the Windows leg fetches its agent.

The three files are:

    m14-user.plist       the dslocal user record, with SALTED-SHA512-PBKDF2 ShadowHashData
    m14-kcpassword       the automatic-login password, XOR'd against Apple's fixed key
    m14-firstboot.sh     (copied, not generated - see recovery/firstboot.sh)
    org.easyvm.firstboot.plist  (copied)

= THE RECORD SHAPE IS MEASURED, NOT INVENTED ===========================================

It is the same shape dockur/macos's `create.py` writes and its `validate.py` checks, because that is
the shape a macOS directory-service login actually reads: uid 501, gid 20, `/bin/bash`, a generated
UID, and `authentication_authority` naming exactly the hash scheme in `ShadowHashData`. A file that
merely looks like a plist is not enough - the login checks the authority string against the data.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import plistlib
import secrets
import sys
import uuid


# APPLE'S FIXED KEY. `kcpassword` is the login password XOR'd against this and zero-padded to a
# multiple of 12. It is obfuscation, not encryption, and it is exactly what loginwindow expects.
KCPASSWORD_KEY = bytes([125, 137, 82, 35, 210, 188, 221, 234, 163, 185, 31])


def kcpassword(password: str) -> bytes:
    data = bytearray(password.encode("utf-8")) + b"\0"
    if len(data) % 12:
        data += b"\0" * (12 - len(data) % 12)
    for i in range(len(data)):
        data[i] ^= KCPASSWORD_KEY[i % len(KCPASSWORD_KEY)]
    return bytes(data)


def user_plist(username: str, password: str) -> bytes:
    generated_uid = str(uuid.uuid4()).upper()
    iterations = 30000 + secrets.randbelow(20000)
    salt = secrets.token_bytes(32)
    entropy = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt,
                                  iterations, dklen=128)
    shadow = {"SALTED-SHA512-PBKDF2": {"entropy": entropy,
                                       "iterations": iterations,
                                       "salt": salt}}
    shadow_data = plistlib.dumps(shadow, fmt=plistlib.FMT_BINARY)

    writers = ["_writers_hint", "_writers_jpegphoto", "_writers_passwd",
               "_writers_picture", "_writers_realname", "_writers_UserCertificate"]
    record = {
        "name": [username],
        "uid": ["501"],
        "gid": ["20"],
        "home": ["/Users/" + username],
        "realname": [username],
        "shell": ["/bin/bash"],
        "generateduid": [generated_uid],
        "passwd": ["********"],
        "authentication_authority": [";ShadowHash;HASHLIST:<SALTED-SHA512-PBKDF2>"],
        "ShadowHashData": [shadow_data],
    }
    for key in writers:
        record[key] = [username]
    return plistlib.dumps(record, fmt=plistlib.FMT_XML, sort_keys=False)


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: %s <outdir> <username> <password>" % sys.argv[0], file=sys.stderr)
        return 2
    outdir, username, password = sys.argv[1:]
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)

    (out / "m14-user.plist").write_bytes(user_plist(username, password))
    (out / "m14-kcpassword").write_bytes(kcpassword(password))
    print("wrote %s/m14-user.plist and m14-kcpassword for %r" % (outdir, username))
    return 0


if __name__ == "__main__":
    sys.exit(main())

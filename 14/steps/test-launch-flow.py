#!/usr/bin/env python3
"""Exercise launch.sh's control flow with stub binaries, so its logic is proven before a 3-hour run.

= WHAT THIS CATCHES, AND WHAT IT DOES NOT ==============================================

It runs `launch.sh` under a fake PATH where `diskutil`, `startosinstall`, `mount`, `curl` and
`PlistBuddy` are small scripts that record what they were asked to do and answer the way the real
tools do. That proves the ORDER and the BRANCHES:

    wait for share -> find startosinstall -> check its flags -> pick disk -> erase -> trap -> payload

It cannot prove that Apple's real `startosinstall` behaves as expected - only a real boot can - but it
turns "does the shell logic hang together" into a test that runs in a second.

The stub `startosinstall` raises SIGUSR1 on its own PID's parent exactly as the real one does at the
end of its prepare phase, which is the signal the whole payload depends on.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
LAUNCH = HERE / "recovery" / "launch.sh"


def make_stubs(bindir: pathlib.Path, *, disk_size: int = 137438953472) -> None:
    bindir.mkdir(parents=True, exist_ok=True)

    def stub(name: str, body: str) -> None:
        p = bindir / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    # curl: ALWAYS succeeds. This test is about launch.sh's branches, not HTTP - the real fetch was
    # already proven on a booted image (SERVED /alive in the probe). A stub that always returns 0
    # lets the share-wait pass immediately and every subsequent fetch "deliver" nothing, which is
    # enough to reach the trap.
    stub("curl", 'exit 0\n')

    # diskutil: `list physical` names disk9; `info /dev/disk9` reports a big writable disk;
    # `eraseDisk` makes the target volume appear.
    stub("diskutil", f'''
case "$1" in
  list) echo "/dev/disk9"; echo "/dev/disk5";;
  info)
    if [ "$2" = "/dev/disk9" ]; then
      echo "   Read-Only Media:          No"
      echo "   Disk Size:               137.4 GB ({disk_size} Bytes) (exactly 268435456 512-Byte-Units)"
    else
      echo "   Read-Only Media:          Yes"
      echo "   Disk Size:               800 MB (800000000 Bytes)"
    fi;;
  eraseDisk)
    echo "eraseDisk $*"
    mkdir -p "$TEST_TARGET_VOL" ;;
esac
''')

    # startosinstall: validates its flags, then sends SIGUSR1 to its parent after a moment.
    stub("startosinstall", """
if [ "$1" = "--usage" ]; then
  printf '%s\\n' --agreetolicense "--rebootdelay <s>" "--pidtosignal <pid>"
  exit 0
fi
echo "startosinstall $*"
# IGNORE the release signal the script sends back: this stub models only the one signal that
# matters (prepare-done going OUT). A real startosinstall handles USR1 as "drop your reboot delay".
trap '' USR1
PID=""
prev=""
for a in "$@"; do [ "$prev" = "--pidtosignal" ] && PID="$a"; prev="$a"; done
[ -n "$PID" ] && kill -USR1 "$PID" 2>/dev/null
sleep 2
exit 0
""")

    # A fake "Install macOS Sonoma.app" whose startosinstall IS the stub, so find_startosinstall
    # locates it through the same glob the real script uses.
    app = bindir.parent / "Apps" / "Install macOS Sonoma.app" / "Contents" / "Resources"
    app.mkdir(parents=True, exist_ok=True)
    (app.parent.parent / "Contents").mkdir(exist_ok=True)
    (app / "startosinstall").symlink_to(bindir / "startosinstall")

    stub("chown", "exit 0\n")
    stub("chmod", "exit 0\n")
    stub("mkdir", 'exec /bin/mkdir "$@"\n')


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        t = pathlib.Path(td)
        bindir = t / "bin"
        target = t / "Volumes" / "Macintosh HD"
        make_stubs(bindir)

        env = dict(os.environ)
        env["PATH"] = "%s:/usr/bin:/bin:/usr/sbin:/sbin" % bindir
        env["TEST_TARGET_VOL"] = str(target)
        # launch.sh hard-codes /Volumes; point TARGET_VOL at our temp dir by overriding the
        # variable the script reads is not possible, so we run a copy with the path rewritten.
        text = LAUNCH.read_text()
        text = text.replace('TARGET_VOL="/Volumes/$TARGET_NAME"',
                            'TARGET_VOL="%s"' % target)
        text = text.replace('LOG=/tmp/easyvm-install.log', 'LOG=%s' % (t / "install.log"))
        text = text.replace('SHARE="${SHARE:-/Volumes/installstate}"',
                            'SHARE="%s"' % (t / "share"))
        # launch.sh now reads its payloads from the 9p share with `cp`; stage them there.
        share = t / "share"
        share.mkdir(parents=True, exist_ok=True)
        for name in ("m14-user.plist", "m14-kcpassword", "m14-firstboot.sh",
                     "org.easyvm.firstboot.plist"):
            (share / name).write_text("stub %s\n" % name)
        # launch.sh sets its own PATH; point it at the stubs so they are what it runs.
        text = text.replace('PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin',
                            'PATH=%s:/usr/bin:/bin:/usr/sbin:/sbin' % bindir)
        # find_startosinstall globs /Volumes/*/Install macOS*.app; point it at our fake app.
        fake_apps = str(bindir.parent / "Apps")
        text = text.replace('/Volumes/*/Install\\ macOS*.app', fake_apps + '/Install\\ macOS*.app')
        text = text.replace("MIN_BYTES=$((16 * 1024 * 1024 * 1024))",
                            "MIN_BYTES=$((1))")
        run = t / "launch-test.sh"
        run.write_text(text)
        run.chmod(0o755)

        # the payload's mkdir -p on the target volume must be able to create under it
        pre = t / "pre"
        # launch.sh ends with `while :; do sleep 60; done` - a REAL install waits there for the
        # reboot. So run it in the background and stop it once it has reported STAGED, which is the
        # moment everything that matters has happened.
        import time
        proc = subprocess.Popen(["sh", str(run)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        logpath = t / "install.log"
        deadline = time.time() + 50
        while time.time() < deadline:
            if logpath.exists() and "STAGED" in logpath.read_text():
                break
            if proc.poll() is not None:
                break
            time.sleep(0.2)
        proc.terminate()
        try:
            r_out, r_err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            r_out, r_err = proc.communicate()
        rc = proc.returncode
        log = logpath.read_text() if logpath.exists() else ""
        marker = target / "private/var/db/.AppleSetupDone"

        ok = True
        def check(label, cond):
            nonlocal ok
            print(("PASS " if cond else "FAIL ") + label)
            ok = ok and cond

        check("startosinstall was invoked", "startosinstall" in log)
        # The log has "waiting for startosinstall" long before either happens, so the check is on
        # the INVOCATION lines: the top-level "eraseDisk ..." and the top-level "startosinstall --".
        ed = log.find("eraseDisk eraseDisk")
        si = log.find("startosinstall --volume")
        check("eraseDisk happened before startosinstall",
              ed != -1 and si != -1 and ed < si)
        check("first-boot payload staged (.AppleSetupDone exists)", marker.exists())
        check("reported STAGED to the share", "STAGED" in log)
        check("no ERROR in the log", "ERROR" not in log)

        if not ok:
            print("\n--- launch log ---\n" + log)
            print("\n--- stderr ---\n" + r_err)
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

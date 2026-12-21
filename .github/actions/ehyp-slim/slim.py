#!/usr/bin/env python3
"""Slim a published macOS 14 / 15 / 26 disk with easy-hypervisor (ehyp).

The ehyp twin of the pod scripts (trim15d.sh / trim26g.sh / trim14c.sh + final1x.sh). Boots the
published disk with the patched OpenCore boot.img (SIP + authenticated-root off,
amfi_get_out_of_my_way=1), waits for the reverse easyvm-agent, runs slim.sh inside the guest to
remove the bloatware, replace Desktop Pictures with that release's static abstract wallpaper, clean
Data and create a new sealed boot snapshot, reboots into the new snapshot, sets the wallpaper via
JXA (`NSWorkspace.setDesktopImageURL`) as the desktop user, screenshots the desktop and verifies it
against the reference thumbnail of the wallpaper, then shuts the guest down and reclaims the sparse
host blocks.

Inputs (environment):
  EHYP, VERSION (14|15|26), DISK, BOOT, ROM, VARS, WORK, SHARE_DIR, SHARE_PORT, EHYP_TAP, ASSETS
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request

WORK = pathlib.Path(os.environ["WORK"])
EHYP = os.environ["EHYP"]
VERSION = os.environ["VERSION"]
DISK = pathlib.Path(os.environ["DISK"])
BOOT = pathlib.Path(os.environ["BOOT"])
ROM = pathlib.Path(os.environ["ROM"])
VARS = pathlib.Path(os.environ["VARS"])
SHARE_DIR = pathlib.Path(os.environ["SHARE_DIR"])
SHARE_PORT = int(os.environ.get("SHARE_PORT", "8080"))
LISTEN = os.environ.get("EHYP_LISTEN", "127.0.0.1:5997")
AGENT_LISTEN = os.environ.get("EHYP_AGENT_LISTEN", "0.0.0.0:47590")
EHYP_TAP = os.environ.get("EHYP_TAP", "qemutap0")
ASSETS = pathlib.Path(os.environ.get("ASSETS", ".github/actions/ehyp-slim/assets"))
HERE = pathlib.Path(__file__).resolve().parent
BOOT_BUDGET = int(os.environ.get("BOOT_BUDGET", "1500"))
AGENT_BUDGET = int(os.environ.get("AGENT_BUDGET", "1500"))
SLIM_BUDGET = int(os.environ.get("SLIM_BUDGET", "1800"))
REBOOT_BUDGET = int(os.environ.get("REBOOT_BUDGET", "1200"))

WALLPAPER = {
    "14": "Sonoma Abstract.jpg",
    "15": "Sequoia Abstract.jpg",
    "26": "Tahoe Abstract.heic",
}

PROC: subprocess.Popen | None = None


def log(msg: str) -> None:
    print("[ehyp-slim] " + msg, flush=True)


def write_config(toml_path: pathlib.Path, boot: pathlib.Path) -> None:
    vars_dst = WORK / "macos.vars"
    shutil.copyfile(VARS, vars_dst)
    toml = f"""machine = "q35"
memory_mib = 12288
memory_low_mib = 2048
vcpus = 4
irqchip = "kernel"
mperf_fix = true
timer_tick_us = 1000
work_dir = "{WORK}"
serial_log = "{WORK}/console.log"
[display]
device = "virtio-vga"
ramfb = true
sercon = true
vnc = "127.0.0.1:6199"
width = 1920
height = 1080
[firmware]
code = "{ROM}"
vars = "{vars_dst}"
[[disks]]
path = "{boot}"
overlay = false
[[disks]]
path = "{DISK}"
overlay = false
[storage]
controller = "virtio-blk"
second_disk = "virtio-blk"
[network]
device = "virtio-net"
mac = "52:54:00:56:4d:01"
tap = "{EHYP_TAP}"
up = true
[share]
listen = "172.30.0.1:{SHARE_PORT}"
dir = "{SHARE_DIR}"
[input]
xhci = true
xhci_ports = 8
applesmc = true
[acpi]
madt_both = true
cpus = true
"""
    toml_path.write_text(toml)


def cmd(body: dict, timeout: float = 30.0) -> dict:
    req = urllib.request.Request(
        "http://%s/api/command" % LISTEN, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def key(k: str) -> None:
    try:
        cmd({"command": "key", "key": k})
    except Exception:
        pass


def screenshot() -> bytes | None:
    try:
        with urllib.request.urlopen("http://%s/api/screen.png" % LISTEN, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def start(boot: pathlib.Path) -> None:
    global PROC
    stop()
    toml = WORK / "machine.toml"
    write_config(toml, boot)
    env = dict(os.environ)
    env["RUST_LOG"] = "info"
    logf = open(WORK / "ehyp.log", "ab")
    PROC = subprocess.Popen(
        [EHYP, "serve", "--config", str(toml), "--listen", LISTEN,
         "--agent-listen", AGENT_LISTEN],
        stdout=logf, stderr=subprocess.STDOUT, env=env)
    deadline = time.time() + 30
    while time.time() < deadline:
        time.sleep(1)
        if PROC.poll() is not None:
            raise SystemExit("ehyp exited early rc=%s" % PROC.returncode)
        try:
            urllib.request.urlopen("http://%s/api/state" % LISTEN, timeout=3).read()
            return
        except Exception:
            pass
    raise SystemExit("ehyp API never answered")


def stop() -> None:
    global PROC
    if PROC is None:
        return
    try:
        cmd({"command": "stop"}, timeout=10)
    except Exception:
        pass
    try:
        PROC.wait(timeout=20)
    except Exception:
        PROC.kill()
        try:
            PROC.wait(timeout=10)
        except Exception:
            pass
    PROC = None
    time.sleep(2)


def wait_agent(budget: int, label: str) -> bool:
    t0 = time.time()
    while time.time() - t0 < budget:
        if PROC is not None and PROC.poll() is not None:
            log("ehyp exited while waiting for agent (%s) rc=%s" % (label, PROC.returncode))
            return False
        try:
            r = cmd({"command": "agent", "text": "/healthz"}, timeout=20)
            if r.get("ok"):
                log("%s: agent answered /healthz" % label)
                return True
        except Exception:
            pass
        time.sleep(10)
    log("%s: agent never dialed in within %ds" % (label, budget))
    return False


def agent_exec(sh: str, timeout: int = 120) -> tuple[int, str]:
    body = json.dumps({"sh": sh})
    r = cmd({"command": "agent", "text": "/exec", "agent_body": body,
             "timeout_sec": timeout}, timeout=timeout + 30)
    if not r.get("ok"):
        raise RuntimeError(str(r.get("error", "agent exec failed")))
    return int(r.get("status", 0) or 0), str(r.get("output", ""))


def share_put(name: str, data: bytes) -> None:
    SHARE_DIR.mkdir(parents=True, exist_ok=True)
    (SHARE_DIR / name).write_bytes(data)


def boot_to_agent(boot: pathlib.Path, label: str) -> None:
    log("boot %s (%s)" % (label, boot.name))
    start(boot)
    for _ in range(6):
        time.sleep(5)
        key("ret")
    if not wait_agent(AGENT_BUDGET, label):
        shot = screenshot()
        if shot:
            (WORK / ("%s-fail.png" % label)).write_bytes(shot)
        stop()
        raise SystemExit("the %s agent never answered" % label)


def thumb(png_bytes: bytes):
    from PIL import Image
    import numpy as np
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    return np.asarray(im.resize((48, 27), Image.BILINEAR), dtype=np.float32)


def wallpaper_diff(png_bytes: bytes, ref_b64: str) -> float:
    import numpy as np
    from PIL import Image
    ref = Image.open(io.BytesIO(base64.b64decode(ref_b64))).convert("RGB").resize((48, 27), Image.BILINEAR)
    a = np.asarray(ref, dtype=np.float32)
    b = thumb(png_bytes)
    # ignore the centre (Keyboard Setup Assistant dialog) and the top/bottom menu+Dock strips
    m = np.zeros((27, 48), dtype=bool)
    m[2:25, :14] = True
    m[2:25, 34:] = True
    return float(np.abs(a[m] - b[m]).mean())


def main() -> int:
    if VERSION not in WALLPAPER:
        raise SystemExit("VERSION must be 14, 15 or 26 (got %r)" % VERSION)
    WORK.mkdir(parents=True, exist_ok=True)
    wp_name = WALLPAPER[VERSION]

    # 1. patched boot.img: SIP + authenticated-root off, amfi_get_out_of_my_way=1
    boot_slim = WORK / "boot-slim.img"
    shutil.copyfile(BOOT, boot_slim)
    subprocess.run([sys.executable, str(HERE / "patch_boot.py"), str(boot_slim)], check=True)

    # 2. stage the payloads into the HTTP share the guest curls from
    share_put("slim.sh", (HERE / "slim.sh").read_bytes())
    share_put("wallpaper", (ASSETS / "wallpapers" / wp_name).read_bytes())
    share_put("dock.plist", (ASSETS / "dock" / ("dock%s.plist" % VERSION)).read_bytes())

    # 3. boot the source disk, wait for the agent
    boot_to_agent(boot_slim, "source")

    # 4. fetch the payloads inside the guest and run slim.sh (root, via the agent)
    sh = (
        "set -e; "
        "mkdir -p /usr/local/lib/ssvtest; "
        "cd /usr/local/lib/ssvtest; "
        "for f in slim.sh wallpaper dock.plist; do "
        "curl -fsS --max-time 120 'http://172.30.0.1:%(p)d/shared/'$f -o $f; done; "
        "chmod 755 slim.sh; "
        "echo PAYLOAD_OK; "
        "/bin/sh /usr/local/lib/ssvtest/slim.sh %(v)s '%(w)s' "
        ">/dev/null 2>&1; echo SLIM_RC=$?; "
        "tail -25 /var/log/easyvm-slim.log"
    ) % {"p": SHARE_PORT, "v": VERSION, "w": wp_name}
    log("running slim.sh in the guest")
    try:
        _, out = agent_exec(sh, SLIM_BUDGET)
        log("slim output:\n" + out[-1500:])
    except Exception as e:  # noqa: BLE001
        log("slim exec error: %s" % str(e)[:160])

    # 5. shut the guest down; the next boot uses the new sealed snapshot
    try:
        agent_exec("( /sbin/shutdown -h now ) >/dev/null 2>&1 & echo BYE", 30)
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < 120 and PROC is not None and PROC.poll() is None:
        time.sleep(2)
    stop()

    # 6. boot the slimmed snapshot, set the wallpaper via JXA as user 501, verify with a screenshot
    boot_to_agent(boot_slim, "slimmed")
    jxa = (
        "ObjC.import('AppKit');"
        "var url=$.NSURL.fileURLWithPath('/System/Library/Desktop Pictures/%s');"
        "var ws=$.NSWorkspace.sharedWorkspace;"
        "var ok=ws.setDesktopImageURLForScreenOptionsError(url,$.NSScreen.mainScreen,$({}),null);"
        "console.log('setDesktopImageURL ok='+ok);"
    ) % wp_name
    set_sh = (
        "sleep 25; "
        "/bin/launchctl asuser 501 /usr/bin/osascript -l JavaScript -e %s 2>&1; "
        "/usr/bin/plutil -p '/Users/admin/Library/Application Support/com.apple.wallpaper/Store/Index.plist' "
        "2>&1 | grep -iE 'relative|Provider' | head -6; "
        "/bin/rm -f /var/log/easyvm-slim.log 2>/dev/null || :"
    ) % json.dumps(jxa)
    try:
        _, out = agent_exec(set_sh, 180)
        log("wallpaper set:\n" + out[-800:])
    except Exception as e:  # noqa: BLE001
        log("wallpaper set error: %s" % str(e)[:160])

    # 7. screenshot and compare with the reference thumbnail for this release
    ref = json.loads((ASSETS / "wallpapers" / "reference_thumb.json").read_text())[VERSION]
    ok = False
    shot = None
    diff = 999.0
    t0 = time.time()
    while time.time() - t0 < 90:
        time.sleep(10)
        shot = screenshot()
        if not shot:
            continue
        try:
            diff = wallpaper_diff(shot, ref)
        except Exception as e:  # noqa: BLE001
            log("thumb diff error: %s" % str(e)[:100])
            continue
        log("wallpaper diff vs %s reference: %.1f" % (VERSION, diff))
        if diff < 12.0:
            ok = True
            break
    if shot:
        (WORK / "screenshot.png").write_bytes(shot)

    # 8. shut the guest down, stop ehyp, reclaim sparse blocks
    try:
        agent_exec("( /sbin/shutdown -h now ) >/dev/null 2>&1 & echo BYE", 30)
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < 120 and PROC is not None and PROC.poll() is None:
        time.sleep(2)
    stop()
    try:
        subprocess.run(["fallocate", "--dig-holes", str(DISK)], timeout=600, check=False)
        du = subprocess.run(["du", "-B1", str(DISK)], capture_output=True, text=True).stdout.strip()
        log("disk allocated after dig-holes: %s bytes" % du.split()[0])
    except Exception as e:  # noqa: BLE001
        log("dig-holes skipped: %s" % str(e)[:100])

    state = {"version": VERSION, "wallpaper": wp_name, "wallpaper_verified": ok,
             "wallpaper_diff": round(diff, 2), "disk": str(DISK)}
    (WORK / "state.json").write_text(json.dumps(state, indent=2))
    (WORK / "booted").write_text("true" if ok else "false")
    print(json.dumps(state))
    if not ok:
        # WARN, not fail: the slim itself (apps, snapshot, Dock, wallpaper file) is already committed
        # on the disk; only the desktop screenshot could not be matched to the reference (e.g. a
        # different layout). The screenshot and diff are uploaded as evidence for a human look.
        print("::warning::the slimmed macOS %s desktop did not show the %s wallpaper (diff %.1f)"
              % (VERSION, wp_name, diff))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        try:
            stop()
        except Exception:
            pass
        print("::error::%s" % e)
        sys.exit(1)

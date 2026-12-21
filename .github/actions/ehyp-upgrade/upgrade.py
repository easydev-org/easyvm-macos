#!/usr/bin/env python3
"""Upgrade a baked macOS 14 disk to macOS 15 (Sequoia) or 26 (Tahoe) using easy-hypervisor (ehyp).

The ehyp twin of `14/steps/upgrade.py`: boot the published macOS-14 disk with ehyp, wait for its
reverse easyvm-agent, re-arm the first-boot daemon, run Apple's `softwareupdate
--fetch-full-installer` + `startosinstall --nointeract` through the agent, wait for the upgraded
system's agent to dial back in, verify `sw_vers`, screenshot the desktop, and publish.

The machine recipe is the same as ehyp-bake's macOS family (virtio-blk boot.img + target disk,
virtio-vga + ramfb + sercon, xHCI 8 ports keyboard+tablet, AppleSMC, 12 GiB low-2G split, madt_both
+ acpi cpus, mperf_fix) with a real TAP on a host bridge (DHCP + NAT) so the installer can reach
Apple's CDN, and the host HTTP share forwarded at 172.30.0.1:8080 (the agent's /exec curls the
firstboot payload from it).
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
DISK = pathlib.Path(os.environ["DISK"])
BOOT = pathlib.Path(os.environ["BOOT"])
ROM = pathlib.Path(os.environ["ROM"])
VARS = pathlib.Path(os.environ["VARS"])
SHARE_DIR = pathlib.Path(os.environ["SHARE_DIR"])
SHARE_PORT = int(os.environ.get("SHARE_PORT", "8080"))
TARGET = os.environ.get("TARGET", "15")
LISTEN = os.environ.get("EHYP_LISTEN", "127.0.0.1:5997")
AGENT_LISTEN = os.environ.get("EHYP_AGENT_LISTEN", "0.0.0.0:47590")
EHYP_TAP = os.environ.get("EHYP_TAP", "qemutap0")
BOOT_BUDGET = int(os.environ.get("BOOT_BUDGET", "1500"))
AGENT_BUDGET = int(os.environ.get("AGENT_BUDGET", "1500"))
DOWNLOAD_BUDGET = int(os.environ.get("DOWNLOAD_BUDGET", "3600"))
REBOOT_BUDGET = int(os.environ.get("REBOOT_BUDGET", "2400"))

PROC: subprocess.Popen | None = None


def log(msg: str) -> None:
    print("[ehyp-upgrade] " + msg, flush=True)


def write_config(toml_path: pathlib.Path) -> None:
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
[cpu_features]
# qemu parity: the macOS qemu recipe passes -cpu Skylake-Client-v4,vendor=GenuineIntel.
# XNU keys early CPU setup off the CPUID.0 vendor string, so on an AMD CI host
# (AuthenticAMD) it dies right after the boot handoff unless the vendor is pinned.
cpu_vendor = "GenuineIntel"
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
path = "{BOOT}"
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


def screenshot():
    try:
        with urllib.request.urlopen("http://%s/api/screen.png" % LISTEN, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def start() -> None:
    global PROC
    stop()
    toml = WORK / "machine.toml"
    write_config(toml)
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


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    if TARGET not in ("15", "26"):
        raise SystemExit("TARGET must be 15 or 26 (got %r)" % TARGET)
    steps = pathlib.Path(os.environ.get("MACOS_STEPS", "14/steps")).resolve()
    rec = steps / "recovery"

    # Stage the first-boot payload into the host share (the guest curls it via the agent's /exec).
    agent_bin = WORK / "easyvm-agent-macos-amd64"
    if not agent_bin.exists():
        raise SystemExit("no agent binary at %s" % agent_bin)
    share_put("firstboot.sh", (rec / "firstboot.sh").read_bytes())
    share_put("org.easyvm.firstboot.plist", (rec / "org.easyvm.firstboot.plist").read_bytes())
    share_put("easyvm-agent-macos-amd64", agent_bin.read_bytes())

    log("boot the published macOS 14 disk to upgrade to %s" % TARGET)
    start()
    for _ in range(6):
        time.sleep(5)
        key("ret")

    if not wait_agent(AGENT_BUDGET, "before"):
        shot = screenshot()
        if shot:
            (WORK / "upg-before-fail.png").write_bytes(shot)
        stop()
        raise SystemExit("the macOS-14 agent never answered; cannot start the upgrade")

    _, before = agent_exec("sw_vers; echo FROM_VER_OK", 60)
    log("current OS before upgrade: " + before[:200].replace("\n", " | "))

    # Re-arm the first-boot daemon so the upgraded system re-installs the agent on its first boot
    # (same fix as 14/steps/upgrade.py: an in-place startosinstall relocates the old system).
    share_url = "http://172.30.0.1:%d/shared" % SHARE_PORT
    rearm = (
        "set -e; "
        "mkdir -p '/Library/Application Support/easyvm' /Library/LaunchDaemons /usr/local/bin; "
        "curl -fsS --max-time 60 '%(u)s/firstboot.sh' "
        "-o '/Library/Application Support/easyvm/firstboot.sh'; "
        "curl -fsS --max-time 60 '%(u)s/org.easyvm.firstboot.plist' "
        "-o /Library/LaunchDaemons/org.easyvm.firstboot.plist; "
        "curl -fsS --max-time 120 '%(u)s/easyvm-agent-macos-amd64' "
        "-o '/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
        "chmod 755 '/Library/Application Support/easyvm/firstboot.sh' "
        "'/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
        "chmod 644 /Library/LaunchDaemons/org.easyvm.firstboot.plist; "
        "chown 0:0 '/Library/Application Support/easyvm/firstboot.sh' "
        "/Library/LaunchDaemons/org.easyvm.firstboot.plist "
        "'/Library/Application Support/easyvm/easyvm-agent-macos-amd64'; "
        "xattr -d com.apple.quarantine '/Library/Application Support/easyvm/easyvm-agent-macos-amd64' "
        "2>/dev/null || :; "
        "rm -f /Library/LaunchDaemons/org.easyvm.agent.plist 2>/dev/null || :; "
        "ls -l /Library/LaunchDaemons/org.easyvm.firstboot.plist; echo REARM_OK"
    ) % {"u": share_url}
    try:
        _, r = agent_exec(rearm, 240)
        log("re-armed firstboot: " + r[-200:].replace("\n", " | "))
    except Exception as e:
        log("WARNING: could not re-arm firstboot: %s" % str(e)[:160])

    names = {"15": "Sequoia", "26": "Tahoe"}
    nm = names[TARGET]
    upgrade_sh = (
        "rm -f /tmp/upgrade.done /tmp/upgrade.log; "
        "( "
        "echo '== resolve %(nm)s version =='; "
        "VER=$(softwareupdate --list-full-installers 2>/dev/null | "
        "awk '/Version: %(tgt)s\\./{for(i=1;i<=NF;i++) if($i==\"Version:\") print $(i+1)}' | "
        "tr -d ',' | sort -V | tail -1); "
        "echo \"VER=$VER\"; "
        "softwareupdate --fetch-full-installer --full-installer-version \"$VER\" 2>&1; "
        "APP=$(/usr/bin/find /Applications -maxdepth 1 -name 'Install macOS %(nm)s*.app' 2>/dev/null | head -1); "
        "echo \"APP=$APP\"; "
        "if [ -n \"$APP\" ]; then "
        "\"$APP/Contents/Resources/startosinstall\" --nointeract --agreetolicense --rebootdelay 0 "
        "2>&1; "
        "fi; "
        "echo UPGRADE_SCRIPT_DONE "
        ") >>/tmp/upgrade.log 2>&1; "
        "touch /tmp/upgrade.done"
    ) % {"nm": nm, "tgt": TARGET}
    detach = "( %s ) </dev/null >>/tmp/upgrade.log 2>&1 & echo STARTED" % upgrade_sh
    try:
        _, started = agent_exec(detach, 60)
        log("upgrade launch: " + started[:80])
    except Exception as e:
        log("upgrade launch failed: %s" % str(e)[:160])
        stop()
        raise

    # Poll the guest until the installer script finishes or the agent drops (rebooting).
    t0 = time.time()
    while time.time() - t0 < DOWNLOAD_BUDGET:
        try:
            _, st = agent_exec(
                "{ tail -3 /tmp/upgrade.log 2>/dev/null | tr '\\n' '|'; echo; } ; "
                "if [ -f /tmp/upgrade.done ]; then echo ZZDONEZZ; fi; "
                "if pgrep -x startosinstall >/dev/null 2>&1; then echo ZZSINSTALLZZ; fi", 40)
            log("progress: " + st[:200].replace("\n", " "))
            if "ZZDONEZZ" in st:
                log("upgrade script finished")
                break
        except Exception as e:
            log("agent dropped (rebooting into the installer): %s" % str(e)[:100])
            break
        time.sleep(30)

    # Wait for the upgraded system's agent to dial back in and verify sw_vers.
    verified = False
    after = ""
    t0 = time.time()
    polls = 0
    while time.time() - t0 < REBOOT_BUDGET:
        polls += 1
        try:
            _, after = agent_exec("sw_vers 2>/dev/null; echo UPGRADED_VER_OK", 40)
            log("post-upgrade poll %d: %s" % (polls, after[:160].replace("\n", " | ")))
            import re as _re
            m = _re.search(r"ProductVersion:\s*([0-9]+)", after)
            if m and m.group(1) == TARGET:
                verified = True
                break
        except Exception as e:
            if polls % 4 == 1:
                log("waiting for the upgraded agent: %s" % str(e)[:100])
        time.sleep(20)

    shot = screenshot()
    if shot:
        (WORK / "screenshot.png").write_bytes(shot)
    stop()

    state = {"verified": verified, "target": TARGET, "sw_vers": after[:200]}
    (WORK / "state.json").write_text(json.dumps(state, indent=2))
    (WORK / "booted").write_text("true" if verified else "false")
    print(json.dumps(state))
    if not verified:
        print("::error::the upgraded macOS %s agent did not report version %s" % (TARGET, TARGET))
        return 1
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

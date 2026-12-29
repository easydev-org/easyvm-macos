#!/usr/bin/env python3
"""Boot one PUBLISHED disk with easy-hypervisor (ehyp) and prove the guest reaches its desktop.

Inputs come from the environment:
  EHYP        path to the ehyp binary
  FAMILY      "windows" or "macos" — the machine recipe the disk expects
  DISK        path to the sparse raw disk (already pulled + decompressed)
  WORK        evidence directory
  BOOT_TIMEOUT seconds to wait for a drawn desktop

Writes:
  $WORK/ehyp.log      ehyp's stderr/stdout (RUST_LOG=info)
  $WORK/console.log   guest serial console
  $WORK/screenshot.png the frame that proved the desktop
  $WORK/state.json    {booted, family, elapsed_sec, pixels_nonblack, mean, width, height}
  $WORK/booted        "true" or "false"

Exit 0 when the desktop was reached (so the action can continue to the agent leg); the caller reads
$WORK/booted to decide the verdict.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request
import io

WORK = pathlib.Path(os.environ["WORK"])
EHYP = os.environ["EHYP"]
FAMILY = os.environ.get("FAMILY", "windows")
DISK = pathlib.Path(os.environ["DISK"])
BOOT_TIMEOUT = int(os.environ.get("BOOT_TIMEOUT", "600"))
LISTEN = os.environ.get("EHYP_LISTEN", "127.0.0.1:5997")
AGENT_LISTEN = os.environ.get("EHYP_AGENT_LISTEN", "0.0.0.0:47590")


def env_for_family(family: str) -> dict:
    e = dict(os.environ)
    if family == "windows":
        # The recipe the repository's own qemu legs use, translated to ehyp's switches:
        # BochsVBE std-VGA (basicdisplay/vbe), the 1 kHz timer tick that keeps Windows' boot from
        # parking, virtio-blk (the disks are viostor-installed). Input is USB-only: xHCI HID
        # (keyboard + tablet) is always present on pc and is the only keyboard/pointer path
        # (the PS/2 i8042 path was removed from ehyp).
        e.update({
            "RUST_LOG": "info",
            "EASY_HYPERVISOR_VGA": "1",
            "EASY_HYPERVISOR_TIMER_TICK": "1000",
        })
        # Windows Server 2025 ships only the inbox NVMe driver (stornvme) and no viostor, so the
        # primary disk must be exposed as NVMe (DISK0_NVME=1).
        tag = (os.environ.get("DISK_TAG") or "").lower()
        if "server2025" in tag or "server-2025" in tag:
            e["EASY_HYPERVISOR_DISK0_NVME"] = "1"
    elif family == "macos":
        # OpenCore + AppleSMC + virtio-vga (the qemu-shaped 1af4:1050 device macOS binds), xHCI
        # keyboard+tablet, the 2 GiB low + 10 GiB high RAM split XNU needs, 8 xHCI ports, SMC fix-ups.
        e.update({
            "RUST_LOG": "info",
            "EASY_HYPERVISOR_VGA": "1",
            "EASY_HYPERVISOR_VGA_RAMFB": "1",
            "EASY_HYPERVISOR_DISK2_VIRTIO": "1",
            "EASY_HYPERVISOR_APPLESMC": "1",
            "EASY_HYPERVISOR_MPERF_FIX": "1",
            "EASY_HYPERVISOR_MADT_BOTH": "1",
            "EASY_HYPERVISOR_ACPI_CPUS": "1",
            "EASY_HYPERVISOR_XHCI_8PORTS": "1",
            "EASY_HYPERVISOR_LOW_RAM_2G": "1",
            "EASY_HYPERVISOR_GPU_VGA": "1",
            "EASY_HYPERVISOR_VGA_DUMP": "1",
            "EASY_HYPERVISOR_HIDTR": "1",
            "EASY_HYPERVISOR_SERCON": "1",
        })
    else:
        raise SystemExit("unknown family %r (want windows|macos)" % family)
    return e


def write_config(family: str, toml_path: pathlib.Path) -> None:
    """The machine TOML for the family (typed schema, no legacy env switches). Firmware paths are
    taken from $FIRMWARE_DIR / $OVMF_CODE / $OVMF_VARS."""
    fw = pathlib.Path(os.environ.get("FIRMWARE_DIR", ""))
    evio = os.environ.get("EHYP_EVIO", "") == "1"
    evio_toml = ""
    if evio:
        # EVRP runs over evio-channel (replaces the removed reverse easyvm-agent channel).
        evio_toml = (
            "\n[virtio.evio-channel]\n"
            "enabled = true\n"
            "transport = \"auto\"\n"
            "listen = \"evrp:\"\n"
            "[virtio.evio-shmem]\n"
            "enabled = true\n"
            "transport = \"auto\"\n"
            "size_mib = 16\n"
        )
    if family == "windows":
        code = pathlib.Path(os.environ.get("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE_4M.fd"))
        vars_src = pathlib.Path(os.environ.get("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS_4M.fd"))
        vars_dst = WORK / "OVMF_VARS.fd"
        vars_dst.write_bytes(vars_src.read_bytes())
        tag = (os.environ.get("DISK_TAG") or "").lower()
        server2025 = ("server2025" in tag) or ("server-2025" in tag)
        storage = 'controller = "nvme"\n' if server2025 else 'controller = "virtio-blk"\n'
        irq = "allow_msi = true\nallow_intx_fallback = true\n" if server2025 else "allow_msi = false\nallow_intx_fallback = false\n"
        toml = f"""machine = "q35"
memory_mib = 4096
vcpus = 2
irqchip = "kernel"
work_dir = "{WORK}"
serial_log = "{WORK}/console.log"
[display]
device = "stdvga"
vnc = "127.0.0.1:6199"
width = 1024
height = 768
[firmware]
code = "{code}"
vars = "{vars_dst}"
[[disks]]
path = "{DISK}"
overlay = false
[storage]
{storage}
[input]
xhci = true
[irq]
{irq}"""
    else:
        code = fw / "macos.rom"
        vars_dst = WORK / "macos.vars"
        vars_src = fw / "macos.vars"
        vars_dst.write_bytes(vars_src.read_bytes())
        # ocless smoke (action.yml) writes boot-ocless.img into the firmware dir
        boot = fw / os.environ.get("FIRMWARE_BOOT_NAME", "boot.img")
        toml = f"""machine = "q35"
memory_mib = 12288
memory_low_mib = 2048
vcpus = 4
irqchip = "kernel"
mperf_fix = true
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
code = "{code}"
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
[input]
xhci = true
xhci_ports = 8
applesmc = true
[acpi]
madt_both = true
cpus = true
{evio_toml}"""
    toml_path.write_text(toml)


def get_json(url: str, timeout: float = 10.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def screenshot_png() -> bytes | None:
    try:
        with urllib.request.urlopen("http://%s/api/screen.png" % LISTEN, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def analyse(png: bytes):
    from PIL import Image
    import numpy as np
    im = Image.open(io.BytesIO(png)).convert("RGB")
    a = np.asarray(im)
    w, h = im.size
    return {
        "width": w, "height": h,
        "pixels_nonblack": int((a.sum(2) > 30).sum()),
        "mean": round(float(a.mean()), 2),
    }


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    toml_path = WORK / "machine.toml"
    write_config(FAMILY, toml_path)
    env = env_for_family(FAMILY)
    log = open(WORK / "ehyp.log", "wb")
    proc = subprocess.Popen(
        [EHYP, "serve", "--config", str(toml_path), "--listen", LISTEN,
         "--agent-listen", AGENT_LISTEN],
        stdout=log, stderr=subprocess.STDOUT, env=env,
    )
    started = time.time()
    booted = False
    shot = None
    stats = {}
    last_png = None
    try:
        while time.time() - started < BOOT_TIMEOUT:
            time.sleep(5)
            if proc.poll() is not None:
                print("ehyp exited early rc=%s" % proc.returncode)
                break
            png = screenshot_png()
            if not png:
                continue
            last_png = png
            try:
                s = analyse(png)
            except Exception:
                continue
            # Thresholds from the six-disk sweep: OVMF/macOS firmware is dark (mean < 5), a Windows
            # login/desktop is > 25 mean with > 200k non-black pixels; the macOS desktop is > 200k
            # non-black pixels (mean ~200-240), the login window is dark (mean 1.2..5) with > 15000
            # non-black pixels.
            #
            # NOT "any 15k..200k non-black frame": with -v in boot-args XNU prints the verbose boot
            # log to the framebuffer (white text on black, ~88k non-black pixels, mean ~13) and
            # that was accepted as "booted" 5.4 s in, long before the desktop.  The agent leg then
            # started polling the guest 5 s after boot (the agent dials in only after launchd is up)
            # and failed.  Require the desktop (> 200k), or the dark login window (mean <= 6) with
            # > 15k non-black pixels.  A verbose-boot text frame is not accepted.
            if s["pixels_nonblack"] > 200_000:
                booted = True
                shot = png
                stats = s
                break
            if FAMILY == "macos" and 15_000 < s["pixels_nonblack"] < 200_000 and 1.0 < s["mean"] <= 6.0:
                # login window is on screen; acceptable arrival for the boot claim
                booted = True
                shot = png
                stats = s
                break
        if not booted and last_png:
            (WORK / "screenshot.png").write_bytes(last_png)
            try:
                stats = analyse(last_png)
            except Exception:
                stats = {}
    finally:
        # When the desktop was reached the daemon is LEFT RUNNING for the agent leg, which polls the
        # reverse easyvm-agent and then stops it (so a single boot proves BOTH claims). On failure
        # the daemon is stopped here.
        if booted and proc.poll() is None:
            (WORK / "ehyp.pid").write_text(str(proc.pid))
            (WORK / "ehyp.proc").write_text(str(proc.pid))
        else:
            try:
                urllib.request.urlopen(urllib.request.Request(
                    "http://%s/api/command" % LISTEN, method="POST",
                    data=b'{"command":"stop"}',
                    headers={"Content-Type": "application/json"}), timeout=10)
            except Exception:
                pass
            time.sleep(1)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except Exception:
                    proc.kill()
        log.close()

    if shot:
        (WORK / "screenshot.png").write_bytes(shot)
    elapsed = round(time.time() - started, 1)
    state = {"booted": booted, "family": FAMILY, "elapsed_sec": elapsed, **stats}
    (WORK / "state.json").write_text(json.dumps(state, indent=2))
    (WORK / "booted").write_text("true" if booted else "false")
    print(json.dumps(state))
    if not booted:
        print("::warning::the %s disk did not reach a desktop within %ds" % (FAMILY, BOOT_TIMEOUT))
    return 0


if __name__ == "__main__":
    sys.exit(main())

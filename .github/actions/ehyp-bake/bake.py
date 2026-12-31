#!/usr/bin/env python3
"""Bake a macOS disk with easy-hypervisor (ehyp) instead of qemu.

The ehyp twin of `14/steps/install.py` (macos-14-diag-small). The recipe is the one measured on the
pod (2026-12-20):

  * OpenCore boot.img + target disk on virtio-blk (the two disk slots)
  * Recovery medium (dmg2img -> raw HFS) on xHCI USB mass-storage (`usb_disks`)
  * virtio-vga + ramfb + sercon, xHCI 8 ports keyboard+tablet, AppleSMC, 12 GiB low-2G split,
    madt_both + acpi cpus, mperf_fix
  * virtio-net on ehyp's in-process slirp: the host HTTP share is forwarded to the guest at
    172.30.0.1:8080 / 10.0.2.2:8080, and EVRP over evio-channel (`listen = "evrp:"`)

Recovery injection needs NO virtio-9p: `patch_recovery.py` rewrites rc.cdrom.sh so the SECOND entry
(after DiskArbitration and the network are up) fetches launch.sh from the host HTTP share and runs
it; launch.sh fetches the payloads over the same share and POSTs its m14.log back (the host polls
that file). Measured on the pod: curl works on the second entry and prints the share's file.

Phases (same as 14/steps/install.py):
  A  boot patched Recovery; wait for `STAGED` in the share's m14.log
  B  boot the prepared disk; wait for the disk allocation to pass the prepare size and settle
  C  boot Recovery again with FINALIZE on the share (picker-enabled boot.img); wait for `FINALIZED`
  D  boot the installed disk; wait for EVRP over evio-channel (/healthz)

Inputs (environment):
  EHYP, DISK, RECOVERY (raw image), BOOT, ROM, VARS, WORK, SHARE_DIR
  INSTALL_TIMEOUT (default 14400), DISK_GB (default 128)
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import time
import urllib.request

WORK = pathlib.Path(os.environ["WORK"])
EHYP = os.environ["EHYP"]
DISK = pathlib.Path(os.environ["DISK"])
RECOVERY_SRC = pathlib.Path(os.environ["RECOVERY"])  # the Apple Recovery DMG (patched in WORK)
BOOT = pathlib.Path(os.environ["BOOT"])
ROM = pathlib.Path(os.environ["ROM"])
VARS = pathlib.Path(os.environ["VARS"])
SHARE_DIR = pathlib.Path(os.environ["SHARE_DIR"])
SHARE_PORT = int(os.environ.get("SHARE_PORT", "8080"))
LISTEN = os.environ.get("EHYP_LISTEN", "127.0.0.1:5997")
# AGENT_LISTEN removed: EVRP runs over evio-channel (listen = "evrp:")
DISK_GB = int(os.environ.get("DISK_GB", "128"))
# Diagnostic resume: "A" (default) runs all phases; "C" / "D" resume an existing prepared/finalized
# disk without redoing the earlier phases (used to verify a later phase on the pod without waiting
# for the 25-minute Recovery copy again).
START_PHASE = os.environ.get("START_PHASE", "A")
BOOT_BUDGET = int(os.environ.get("BOOT_BUDGET", "1500"))
INSTALL_BUDGET = int(os.environ.get("INSTALL_BUDGET", str(int(os.environ.get("INSTALL_TIMEOUT", "14400")))))
APPLY_BUDGET = int(os.environ.get("APPLY_BUDGET", "3600"))
FINALIZE_BUDGET = int(os.environ.get("FINALIZE_BUDGET", "1800"))
AGENT_BUDGET = int(os.environ.get("AGENT_BUDGET", "1500"))

PROC: subprocess.Popen | None = None


def log(msg: str) -> None:
    print("[ehyp-bake] " + msg, flush=True)


def prepare_recovery() -> pathlib.Path:
    """Patch the Apple Recovery DMG (rc.cdrom.sh -> HTTP-share bootstrap) and convert it to the raw
    HFS disk image the guest sees on USB mass-storage. The patch is applied to the DMG's compressed
    blkx chunks (the same patch 14/steps/install.py applies for qemu), then dmg2img expands it."""
    raw = WORK / "recovery.raw"
    dmg = WORK / "recovery.dmg"
    shutil.copyfile(RECOVERY_SRC, dmg)
    steps = pathlib.Path(os.environ.get("MACOS_STEPS", "14/steps")).resolve()
    sys.path.insert(0, str(steps))
    from patch_recovery import patch_image  # noqa: E402
    patch_image(str(dmg))
    subprocess.run(["dmg2img", str(dmg), str(raw)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("patched recovery -> %s (%d bytes)" % (raw, raw.stat().st_size))
    return raw


def write_config(toml_path: pathlib.Path, recovery: bool, picker_boot: bool = False) -> None:
    vars_dst = WORK / "macos.vars"
    shutil.copyfile(VARS, vars_dst)
    boot = pathlib.Path(os.environ["EHYP_BOOT_OVERRIDE"]) if os.environ.get("EHYP_BOOT_OVERRIDE") else (WORK / "boot-finalize.img" if picker_boot else BOOT)
    usb = f'usb_disks = ["{WORK / "recovery.raw"}"]\n' if recovery else ""
    tap = os.environ.get("EHYP_TAP", "")
    if tap:
        # Real TAP on the host bridge: the installer downloads the macOS payload from Apple's CDN
        # (swcdn.apple.com), which the in-process slirp cannot reach. The bridge also carries the
        # host HTTP share at 172.30.0.1:<SHARE_PORT>.
        net = f'[network]\ndevice = "virtio-net"\nmac = "52:54:00:56:4d:01"\ntap = "{tap}"\nup = true\n'
        share_listen = f"172.30.0.1:{SHARE_PORT}"
    else:
        net = '[network]\ndevice = "virtio-net"\nmac = "52:54:00:56:4d:01"\n'
        share_listen = f"127.0.0.1:{SHARE_PORT}"
    evio = os.environ.get("EHYP_EVIO", "") == "1"
    evio_toml = ""
    if evio:
        # `evrp:` starts ehyp's in-process EVRP-over-evio bridge (replaces easyvm-agent: the
        # HTTP /api/command agent command serves /healthz /info /exec /shutdown /set_display /
        # /list /get /put /rm over this channel).
        evio_toml = (
            "[virtio.evio-channel]\n"
            "enabled = true\n"
            "transport = \"auto\"\n"
            "listen = \"evrp:\"\n"
            "[virtio.evio-shmem]\n"
            "enabled = true\n"
            "transport = \"auto\"\n"
            "size_mib = 16\n"
        )
    toml = f"""machine = "q35"
memory_mib = 12288
memory_low_mib = 2048
vcpus = 4
irqchip = "kernel"
mperf_fix = true
work_dir = "{WORK}"
serial_log = "{WORK}/console.log"
{usb}[cpu_features]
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
path = "{boot}"
overlay = false
[[disks]]
path = "{DISK}"
overlay = false
[storage]
controller = "virtio-blk"
second_disk = "virtio-blk"
{net}{evio_toml}[share]
listen = "{share_listen}"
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


def click(x: int, y: int) -> None:
    try:
        cmd({"command": "click", "x": x, "y": y})
    except Exception:
        pass


def screenshot():
    try:
        with urllib.request.urlopen("http://%s/api/screen.png" % LISTEN, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def frame_px(png: bytes) -> int:
    from PIL import Image
    import numpy as np
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
    return int((a.sum(2) > 30).sum())


def frame_mean(png: bytes) -> tuple[float, tuple[int, int]]:
    from PIL import Image
    import numpy as np
    im = Image.open(io.BytesIO(png)).convert("L")
    a = np.asarray(im, dtype=np.uint8)
    return float(a.mean()), im.size


def build_ocless_boot() -> pathlib.Path | None:
    """Build the OpenCore-less ESP for PHASE D: xnu-loader + BootKC with evcore prelinked.

    PHASE A/B/C still need OpenCore (the Recovery installer + picker are OpenCore boot.img), but
    the installed disk is booted by xnu-loader.efi with evcore.kext linked into the BootKC by
    kc-builder (scripts/macos-ocless-bootkc.py in easy-hypervisor). No OpenCore, no KDK.
    """
    src = os.environ.get("EHYP_OCLESS_SRC", "")
    kext = os.environ.get("EHYP_OCLESS_KEXT", "")
    boot_img = os.environ.get("EHYP_OCLESS_BOOT", "")
    if not (src and kext and boot_img):
        return None
    loader = pathlib.Path(src) / "loader" / "macos-xnu" / "build" / "xnu-loader.efi"
    out = WORK / "boot-ocless.img"
    log("PHASE D: building OpenCore-less ESP (xnu-loader + kc-builder BootKC with evcore)")
    env = dict(os.environ)
    env["EXTRACT_SCRIPT"] = str(pathlib.Path(os.environ.get("MACOS_STEPS", "14/steps")).resolve().parent.parent / "scripts" / "extract-macos-boot.py")
    subprocess.run(
        [sys.executable, str(pathlib.Path(src) / "scripts" / "macos-ocless-bootkc.py"),
         str(DISK), boot_img, str(loader), kext, str(out)],
        check=True, env=env,
    )
    return out


def start(recovery: bool, picker_boot: bool = False) -> None:
    global PROC
    stop()
    toml = WORK / "machine.toml"
    write_config(toml, recovery=recovery, picker_boot=picker_boot)
    env = dict(os.environ)
    env["RUST_LOG"] = "info"
    logf = open(WORK / "ehyp.log", "ab")
    PROC = subprocess.Popen(
        [EHYP, "serve", "--config", str(toml), "--listen", LISTEN],
        stdout=logf, stderr=subprocess.STDOUT, env=env)
    # wait for the API to answer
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


def share_put(name: str, data: bytes) -> None:
    SHARE_DIR.mkdir(parents=True, exist_ok=True)
    (SHARE_DIR / name).write_bytes(data)


def read_log() -> str:
    try:
        return (SHARE_DIR / "m14.log").read_text(errors="replace")
    except OSError:
        return ""


def wait_log(marker: str, budget: int, label: str) -> str:
    start_t = time.time()
    last_print = 0.0
    while time.time() - start_t < budget:
        txt = read_log()
        if any(line.strip().startswith(marker) for line in txt.splitlines()):
            return txt
        if PROC is not None and PROC.poll() is not None:
            raise SystemExit("ehyp exited during %s rc=%s" % (label, PROC.returncode))
        now = time.time()
        if now - last_print >= 60:
            last_print = now
            tail = " | ".join(txt.strip().splitlines()[-3:])[-240:]
            log("waiting for %s (%ds): %s" % (marker, int(now - start_t), tail or "(m14.log empty)"))
        time.sleep(5)
    raise SystemExit("timeout waiting for %r (%s); last log: %r" % (marker, label, read_log()[-400:]))


def stage_share() -> None:
    """Populate the host share with launch.sh, firstboot.sh, plists, account files, pkgs, evcore."""
    here = pathlib.Path(__file__).resolve().parent
    steps = pathlib.Path(os.environ.get("MACOS_STEPS", "14/steps"))
    acct = WORK / "account"
    subprocess.run([sys.executable, str(steps / "make-account.py"), str(acct),
                    os.environ.get("EASYVM_ADMIN_USER", "admin"),
                    os.environ.get("EASYVM_ADMIN_PASS", "admin")], check=True)
    share_put("launch.sh", (steps / "recovery" / "launch.sh").read_bytes())
    share_put("m14-firstboot.sh", (steps / "recovery" / "firstboot.sh").read_bytes())
    share_put("org.easyvm.firstboot.plist",
              (steps / "recovery" / "org.easyvm.firstboot.plist").read_bytes())
    share_put("m14-user.plist", (acct / "m14-user.plist").read_bytes())
    share_put("m14-kcpassword", (acct / "m14-kcpassword").read_bytes())
    for pkg in ("skipsetup.pkg", "admin.pkg"):
        share_put(pkg, (steps / "recovery" / "pkg" / pkg).read_bytes())
    # EvGpu/evcore kext + EVRP runner replace the old easyvm-agent reverse-connection daemon.
    evcore = WORK / "evcore.tgz"
    if not evcore.exists():
        evcore = pathlib.Path(os.environ.get("EVCORE_TGZ", str(WORK / "evcore.tgz")))
    if evcore.exists():
        share_put("evcore.tgz", evcore.read_bytes())
    runner = pathlib.Path(os.environ.get("EVCORE_RUNNER", str(WORK / "evcore-evrp-runner")))
    if runner.exists():
        share_put("evcore-evrp-runner", runner.read_bytes())
    share_put("m14.log", b"")
    log("staged payloads in %s" % SHARE_DIR)


def make_picker_boot(src_boot: pathlib.Path, dst_boot: pathlib.Path) -> None:
    """Enable OpenCore's Builtin picker (same rewrite as 14/steps/install.py's make_picker_boot)."""
    EFI_START = 2048
    EFI_SECTORS = 522207
    shutil.copyfile(src_boot, dst_boot)
    tmp_efi = dst_boot.with_suffix(".efi")
    with open(dst_boot, "rb") as f:
        f.seek(EFI_START * 512)
        tmp_efi.write_bytes(f.read(EFI_SECTORS * 512))
    cfg = subprocess.run(["mtype", "-i", str(tmp_efi), "::/EFI/OC/config.plist"],
                         capture_output=True, check=True).stdout
    doc = plistlib.loads(cfg)
    b = doc["Misc"]["Boot"]
    b["PickerMode"] = "Builtin"
    b["ShowPicker"] = True
    b["HideAuxiliary"] = False
    b["Timeout"] = 120
    out_cfg = dst_boot.with_suffix(".plist")
    out_cfg.write_bytes(plistlib.dumps(doc))
    subprocess.run(["mcopy", "-o", "-i", str(tmp_efi), str(out_cfg), "::/EFI/OC/config.plist"],
                   check=True)
    with open(dst_boot, "r+b") as f:
        f.seek(EFI_START * 512)
        f.write(tmp_efi.read_bytes())
    tmp_efi.unlink(missing_ok=True)
    out_cfg.unlink(missing_ok=True)


def alloc_mib() -> int:
    return int(subprocess.run(["du", "-B1", str(DISK)], capture_output=True, text=True)
               .stdout.split()[0]) >> 20


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    if not DISK.exists():
        subprocess.run(["truncate", "-s", f"{DISK_GB}G", str(DISK)], check=True)
    stage_share()
    prepare_recovery()

    # ---------------- PHASE A: Recovery, patch -> STAGED ----------------
    if START_PHASE == "A":
        log("PHASE A: boot patched Recovery")
        start(recovery=True)
        for _ in range(8):
            time.sleep(5)
            key("ret")
        try:
            wait_log("STAGED", INSTALL_BUDGET, "STAGED")
        except SystemExit as e:
            shot = screenshot()
            if shot:
                (WORK / "phaseA-fail.png").write_bytes(shot)
            stop()
            raise
        log("STAGED; disk allocates %d MiB; settling 45s" % alloc_mib())
        time.sleep(45)
        stop()

    # ---------------- PHASE B: apply ----------------
    #
    # The prepared disk boots Apple's installer, which APPLIES the OS and reboots into the installed
    # system's Setup Assistant. The qemu leg detected the commit by the disk allocation growing past
    # 29.5 GiB (it booted Phase B with discard=unmap OFF so TRIM could not shrink the file). On ehyp
    # virtio-blk always advertises DISCARD, so the guest TRIMs during the apply and the allocation
    # DROPS (measured: 27802 MiB -> 14692 MiB) even though the apply committed. The unambiguous
    # signal on ehyp is the screen: the Setup Assistant is a bright full-screen page (mean ~230,
    # > 1.5M non-black pixels), while the installer's progress page is dark (~1..5). Accept either
    # that or the allocation passing 29.5 GiB.
    if START_PHASE in ("A", "B"):
        log("PHASE B: boot the prepared disk so Apple's installer applies the OS")
        applied = 0
        committed = False
        for attempt in range(4):
            start(recovery=False)
            for _ in range(6):
                time.sleep(5)
                key("ret")
            t0 = time.time()
            stable = 0
            last = -1
            grew = False
            bright = 0
            while time.time() - t0 < APPLY_BUDGET:
                time.sleep(30)
                mib = alloc_mib()
                if int(time.time() - t0) % 300 < 30:
                    log("PHASE B: disk allocates %d MiB (%ds)" % (mib, int(time.time() - t0)))
                if mib >= 29500:
                    grew = True
                if grew and mib == last:
                    stable += 1
                    if stable >= 8:
                        break
                else:
                    stable = 0
                last = mib
                png = screenshot()
                if png:
                    try:
                        mean, (w, h) = frame_mean(png)
                        px = int((frame_px(png)))
                        # The installed system's first screen is the Setup Assistant: a full-screen
                        # light page (measured 76.7 gray during the transition, 229.7 on the country
                        # page), vs the installer's dark progress screen (mean ~1..5). Require two
                        # consecutive bright full-screen frames so a transient frame cannot end the
                        # wait.
                        if w >= 1200 and mean > 40.0 and px > 1_500_000:
                            bright += 1
                            if bright >= 2:
                                (WORK / "phaseB-setup-assistant.png").write_bytes(png)
                                log("PHASE B: Setup Assistant on screen (mean %.1f, %d px) - apply committed"
                                    % (mean, px))
                                committed = True
                                break
                        else:
                            bright = 0
                    except Exception:
                        pass
                # The apply takes ~13-14 minutes on this host (STAGED -> Setup Assistant measured
                # 05:03:27 -> 05:16:48). The old 12-minute stall cutoff broke out BEFORE the Setup
                # Assistant appeared and restarted the installer forever. Give it 30 minutes.
                if not grew and time.time() - t0 > 30 * 60:
                    break
            applied = alloc_mib()
            log("PHASE B attempt %d: disk %d MiB committed=%s" % (attempt + 1, applied, committed))
            stop()
            if committed or applied >= 29500:
                committed = True
                break
        if not committed:
            raise SystemExit("PHASE B apply did not commit (disk %d MiB)" % applied)

    # ---------------- PHASE C: finalize ----------------
    if START_PHASE in ("A", "B", "C"):
        log("PHASE C: boot Recovery (picker) to finalize the live Data volume")
        make_picker_boot(BOOT, WORK / "boot-finalize.img")
        share_put("FINALIZE", b"1\n")
        start(recovery=True, picker_boot=True)
        # THE PICKER IS OPENCORE'S TEXT BOOT MENU, NOT ICONS (MEASURED on the pod 2026-12-21):
        #
        #   OpenCore Boot Menu (REL-105-2025-07-07)
        #   * 1. Macintosh HD
        #     2. Recovery 14.8.9 (dmg)
        #     3. macOS Base System (external)
        #     4. Reset NVRAM
        #     5. Toggle SIP (Disabled)
        #
        # The frame is almost black (mean ~0.5, ~5000 non-black pixels at 1920x1080). Clicking the
        # old icon coordinates did nothing and the following Return booted item 1 (Macintosh HD,
        # the installed system) instead of Recovery. Select item 3 with DOWN, DOWN, RETURN.
        picked = False
        t0 = time.time()
        while time.time() - t0 < 420:
            png = screenshot()
            if not png:
                time.sleep(3)
                continue
            try:
                mean, (w, h) = frame_mean(png)
                px = frame_px(png)
            except Exception:
                time.sleep(3)
                continue
            if w >= 1200 and mean < 60.0 and 2000 < px < 100_000:
                (WORK / "picker-finalize.png").write_bytes(png)
                time.sleep(1)
                # Select item 3 (macOS Base System (external)) from item 1: TWO downs. A keypress can
                # be lost (MEASURED: one down registered -> item 2 "Recovery 14.8.9 (dmg)" booted the
                # stock Recovery menu instead), so verify each down moved the highlight by comparing
                # the frame and retry until it does.
                def selected_row(png_bytes: bytes) -> int | None:
                    # The highlighted row is prefixed with "* " at column 0 of the text menu (rows at
                    # y = 38, 54, 70, 86, 102: items 1..5). MEASURED on a 128 GiB disk CI run: the
                    # highlight moved 1 -> 2 but the second DOWN was lost in the black frame, and the
                    # frame-diff retry kept counting the SAME highlight change again (prev was only
                    # updated on a diff), so it pressed RETURN on item 2 "Recovery 14.8.9 (dmg)" and
                    # booted the stock Recovery (Setup Assistant). Read the star row instead.
                    from PIL import Image
                    import numpy as np
                    x = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("L"))
                    for i, y0 in enumerate((38, 54, 70, 86, 102), start=1):
                        if int((x[y0 - 2:y0 + 12, 0:14] > 60).sum()) > 5:
                            return i
                    return None

                row = selected_row(png)
                log("picker: selected row %s" % row)
                for _ in range(16):
                    if row is None:
                        cur = screenshot()
                        if cur:
                            row = selected_row(cur)
                            if row is not None:
                                log("picker: selected row %s" % row)
                        if row is None:
                            time.sleep(1.5)
                            continue
                    if row >= 3:
                        break
                    key("down")
                    time.sleep(1.5)
                    cur = screenshot()
                    if not cur:
                        continue
                    new_row = selected_row(cur)
                    if new_row is not None and new_row != row:
                        row = new_row
                        prev = cur
                        log("picker: selected row %d" % row)
                    else:
                        time.sleep(1.0)
                if row != 3:
                    log("picker: selected row %s, wanted 3 (macOS Base System)" % row)
                    stop()
                    raise SystemExit("could not select macOS Base System in the OpenCore picker")
                key("ret")
                picked = True
                log("selected macOS Base System in the OpenCore text picker (mean %.1f, %d px, row %s)"
                    % (mean, px, row))
                break
            time.sleep(3)
        if not picked:
            log("picker not detected; aborting phase C")
            stop()
            raise SystemExit("OpenCore picker not detected")
        try:
            wait_log("FINALIZED", FINALIZE_BUDGET, "FINALIZED")
        except SystemExit:
            shot = screenshot()
            if shot:
                (WORK / "phaseC-fail.png").write_bytes(shot)
            stop()
            raise
        log("FINALIZED")
        stop()


    # ---------------- PHASE D: boot installed disk, wait for EVRP over evio ----------------
    log("PHASE D: boot the installed disk and wait for EVRP over evio-channel")
    ocless = build_ocless_boot()
    if ocless is not None:
        os.environ["EHYP_BOOT_OVERRIDE"] = str(ocless)
        log("PHASE D: booting OpenCore-less ESP %s" % ocless)
    start(recovery=False)
    for _ in range(6):
        time.sleep(5)
        key("ret")
    t0 = time.time()
    agent_ok = False
    info = ""
    while time.time() - t0 < AGENT_BUDGET:
        time.sleep(5)
        try:
            r = cmd({"command": "agent", "text": "/healthz"})
            if r.get("ok"):
                agent_ok = True
                info = str(r.get("output", ""))
                break
        except Exception:
            pass
    shot = screenshot()
    if shot:
        (WORK / "screenshot.png").write_bytes(shot)
    log("evio EVRP connected=%s info=%r" % (agent_ok, info[:120]))
    stop()

    state = {"booted": True, "agent_connected": agent_ok, "disk_mib": alloc_mib()}
    (WORK / "state.json").write_text(json.dumps(state, indent=2))
    (WORK / "booted").write_text("true")
    print(json.dumps(state))
    return 0 if agent_ok else 1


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

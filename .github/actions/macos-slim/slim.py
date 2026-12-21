#!/usr/bin/env python3
"""Slim a published macOS 14 / 15 / 26 disk into a VM-only image with QEMU/KVM.

The CI port of the pod scripts (trim15d.sh / trim26g.sh / trim14c.sh + final1x.sh). All three
phases run under `qemu-system-x86_64 -machine q35,accel=kvm` with the same machine recipe the pod
used (OpenCore boot.img on virtio-blk, target disk on virtio-blk, AppleSMC, virtio-vga, xHCI
keyboard/tablet, 12 GiB):

  A  boot the patched Recovery DMG (assets/patch_recovery_9p.py rewrites rc.cdrom.sh to mount the
     virtio-9p share at /Volumes/installstate and run assets/recovery/launch.sh). launch.sh stages
     slim.sh + the wallpaper + the cleaned Dock plist + a LaunchDaemon into the Data volume, then
     powers the guest off.
  B  boot the source disk with the patched OpenCore boot.img (csr-active-config=0x87f +
     amfi_get_out_of_my_way=1). The LaunchDaemon runs slim.sh as root: stops softwareupdated (which
     otherwise reverts the broken-seal volume ~22 s after boot), mounts the system volume writable,
     removes the bloatware apps / Templates / man / vim, puts the ONE static abstract wallpaper in
     Desktop Pictures, cleans Data, creates a new sealed boot snapshot with bless and tags it as the
     boot snapshot, installs the cleaned Dock plist, powers off.
  C  boot the slimmed snapshot again, this time with a LaunchDaemon that sets the wallpaper with JXA
     as user 501, creates one more sealed boot snapshot (so the wallpaper Index.plist is inside the
     boot snapshot), powers off. The host screenshots the desktop before the power-off and compares
     it with the reference thumbnail of this release's wallpaper.

Inputs (environment):
  VERSION (14|15|26), DISK, RECOVERY, BOOT, ROM, VARS, WORK, ASSETS
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import time

WORK = pathlib.Path(os.environ["WORK"])
VERSION = os.environ["VERSION"]
DISK = pathlib.Path(os.environ["DISK"])
RECOVERY = pathlib.Path(os.environ["RECOVERY"])
BOOT = pathlib.Path(os.environ["BOOT"])
ROM = pathlib.Path(os.environ["ROM"])
VARS = pathlib.Path(os.environ["VARS"])
ASSETS = pathlib.Path(os.environ.get("ASSETS", ".github/actions/macos-slim/assets"))
HERE = pathlib.Path(__file__).resolve().parent
SHARE = WORK / "installstate"

WALLPAPER = {
    "14": "Sonoma Abstract.jpg",
    "15": "Sequoia Abstract.jpg",
    "26": "Tahoe Abstract.heic",
}

CPU = ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
       "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
       "+xsaveopt,+xgetbv1,+movbe,+rdrand,check")

BOOT_TIMEOUT = int(os.environ.get("BOOT_TIMEOUT", "1800"))


def log(msg: str) -> None:
    print("[macos-slim] " + msg, flush=True)


def write_vars(name: str, csr_ok: bool = True) -> pathlib.Path:
    """Copy the macos.vars template; optionally bake csr-active-config=0x87f into it as well (the
    boot.img NVRAM Add entry does the same; the vars template already carries 0x7f)."""
    dst = WORK / name
    shutil.copyfile(VARS, dst)
    return dst


def patch_boot(src: pathlib.Path, dst: pathlib.Path, picker: bool = False, csr: bool = True) -> None:
    shutil.copyfile(src, dst)
    cmd = [sys.executable, str(HERE / "patch_boot.py")]
    if picker:
        cmd.append("--picker")
    if not csr:
        cmd.append("--no-csr")
    cmd.append(str(dst))
    subprocess.run(cmd, check=True)


def prepare_recovery() -> pathlib.Path:
    """Patch the Apple Recovery DMG in place (copy) and hand the DMG itself to QEMU as the USB
    mass-storage medium, exactly like the pod scripts did (qemu's dmg driver reads UDIF directly)."""
    dmg = WORK / "recovery-patched.dmg"
    shutil.copyfile(RECOVERY, dmg)
    subprocess.run([sys.executable, str(ASSETS / "patch_recovery_9p.py"), str(dmg)], check=True)
    log("patched recovery -> %s (%d bytes)" % (dmg, dmg.stat().st_size))
    return dmg


def qemu_args(mode: str, vars_file: pathlib.Path, recovery_raw: pathlib.Path | None = None) -> list[str]:
    tag = mode
    qmp = WORK / ("qmp-%s.sock" % tag)
    boot_img = WORK / ("boot-picker.img" if recovery_raw is not None else "boot-slim.img")
    args = [
        "qemu-system-x86_64",
        "-machine", "q35,accel=kvm,vmport=off", "-m", "12288",
        "-cpu", CPU, "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        "-drive", "if=pflash,format=raw,readonly=on,file=%s" % ROM,
        "-drive", "if=pflash,format=raw,file=%s" % vars_file,
        "-drive", "file=%s,format=raw,if=none,id=oc" % boot_img,
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=%s,server=on,wait=off" % (WORK / ("qga-%s.sock" % tag)),
        "-device", "isa-serial,chardev=qga0",
        "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0", "-device", "usb-kbd,bus=xhci.0",
    ]
    if recovery_raw is not None:
        args += ["-drive", "file=%s,media=disk,if=none,id=rec,readonly=on" % recovery_raw,
                 "-device", "usb-storage,bus=xhci.0,drive=rec"]
    # discard=unmap (normal-system phases only): the guest's deletes and deleted-snapshot frees must
    # reach the host file, otherwise the sparse raw keeps every block the slim removed. Recovery
    # (Phase A) boots the same way the pod's pickR2.py did, without discard.
    target_drive = ("file=%s,if=none,format=raw,id=target" % DISK)
    if recovery_raw is None:
        target_drive += ",discard=unmap"
    args += [
        "-drive", target_drive,
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1", "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc", "-smbios", "type=2",
        "-device", "virtio-vga", "-audiodev", "none,id=snd0", "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-virtfs", "local,path=%s,mount_tag=installstate,security_model=none" % SHARE,
        "-netdev", "user,id=net0", "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
        "-qmp", "unix:%s,server=on,wait=off" % qmp, "-display", "none",
        "-chardev", "file,id=dbg,path=%s" % (WORK / ("dbg-%s.log" % tag)), "-device", "isa-serial,chardev=dbg",
    ]
    return args


class VM:
    def __init__(self, mode: str, vars_file: pathlib.Path, recovery_raw: pathlib.Path | None = None):
        self.mode = mode
        self.qmp_path = WORK / ("qmp-%s.sock" % mode)
        self.proc = subprocess.Popen(
            qemu_args(mode, vars_file, recovery_raw),
            stdout=open(WORK / ("qemu-%s.out" % mode), "w"), stderr=subprocess.STDOUT)
        self.q = None
        for _ in range(60):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.settimeout(15)
                s.connect(str(self.qmp_path))
                s.recv(4096)
                s.sendall(b'{"execute":"qmp_capabilities"}\n')
                s.recv(4096)
                self.q = s
                break
            except Exception:
                time.sleep(1)
        log("qemu %s pid=%s" % (mode, self.proc.pid))

    def key(self, name: str) -> None:
        if self.q is None:
            return
        try:
            self.q.sendall(json.dumps({"execute": "send-key", "arguments": {
                "keys": [{"type": "qcode", "data": name}]}}).encode() + b"\n")
            self.q.recv(4096)
        except Exception:
            pass

    def screendump(self, path: pathlib.Path) -> bool:
        if self.q is None:
            return False
        try:
            if path.exists():
                path.unlink()
            self.q.sendall(json.dumps({"execute": "screendump", "arguments": {
                "filename": str(path), "format": "png"}}).encode() + b"\n")
            self.q.recv(4096)
            for _ in range(20):
                if path.exists() and path.stat().st_size > 0:
                    time.sleep(0.3)
                    return True
                time.sleep(0.2)
        except Exception:
            pass
        return False

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=20)
            except Exception:
                pass
        if self.q is not None:
            try:
                self.q.close()
            except Exception:
                pass
            self.q = None
        try:
            self.qmp_path.unlink()
        except FileNotFoundError:
            pass


def frame_mean(path: pathlib.Path) -> float:
    from PIL import Image
    import numpy as np
    return float(np.asarray(Image.open(path).convert("L"), dtype=np.uint8).mean())


def thumb_diff(png_bytes: bytes, ref_b64: str) -> float:
    import numpy as np
    from PIL import Image
    ref = Image.open(io.BytesIO(base64.b64decode(ref_b64))).convert("RGB").resize((48, 27), Image.BILINEAR)
    cur = Image.open(io.BytesIO(png_bytes)).convert("RGB").resize((48, 27), Image.BILINEAR)
    a = np.asarray(ref, dtype=np.float32)
    b = np.asarray(cur, dtype=np.float32)
    # ignore the centre (Keyboard Setup Assistant dialog) and the top/bottom menu+Dock strips
    m = np.zeros((27, 48), dtype=bool)
    m[2:25, :14] = True
    m[2:25, 34:] = True
    return float(np.abs(a[m] - b[m]).mean())


def share_clear() -> None:
    SHARE.mkdir(parents=True, exist_ok=True)
    for p in SHARE.iterdir():
        if p.is_file():
            p.unlink()


def share_put(name: str, data: bytes) -> None:
    (SHARE / name).write_bytes(data)


def stage_share(mode: str, wp_name: str) -> None:
    """Populate the 9p share for the Recovery staging phase."""
    share_clear()
    share_put("slim.sh", (HERE / "slim.sh").read_bytes())
    share_put("final.sh", (ASSETS / "final.sh").read_bytes())
    share_put("wallpaper", (ASSETS / "wallpapers" / wp_name).read_bytes())
    share_put("dock.plist", (ASSETS / "dock" / ("dock%s.plist" % VERSION)).read_bytes())
    share_put("launch.sh", (ASSETS / "recovery" / "launch.sh").read_bytes())
    share_put("STAGE_SLIM_STAGE", ("%s|%s\n" % (VERSION, wp_name)).encode())
    share_put("m14.log", b"")


def wait_marker(marker: str, budget: int, vm: VM, press_ret: bool = False) -> str:
    logf = SHARE / "m14.log"
    t0 = time.time()
    last = 0.0
    last_ret = -999.0
    while time.time() - t0 < budget:
        if vm.proc.poll() is not None:
            break
        try:
            txt = logf.read_text(errors="replace")
        except OSError:
            txt = ""
        if marker in txt:
            return txt
        el = time.time() - t0
        # OpenCore's text picker is a dark frame with a small amount of text: mean between 0.3 and
        # 60 (0.0 is the black screen before it appears; pressing Return there can pick the wrong
        # item). The pod's pickR2.py sent Return only on such frames and repeated every 12 s while
        # the share log was still empty, which is what makes a lost key harmless.
        if press_ret and not txt.strip() and el - last_ret >= 12 and el >= 10:
            f = WORK / "phaseA.png"
            if vm.screendump(f):
                try:
                    m = frame_mean(f)
                    log("phase A frame mean %.1f (%ds)" % (m, int(el)))
                    if 0.3 < m < 60.0:
                        vm.key("ret")
                        log("phase A: Return sent at %ds (mean %.1f)" % (int(el), m))
                except Exception:
                    pass
            last_ret = el
        if time.time() - last > 60:
            last = time.time()
            log("waiting for %s (%ds): %s" % (marker, int(el),
                                               " | ".join(txt.strip().splitlines()[-2:])[-200:]))
        time.sleep(3)
    return logf.read_text(errors="replace") if logf.exists() else ""


def boot_until_off(vm: VM, budget: int, press_ret: bool = True) -> None:
    """Wait for the guest to power itself off (or the budget to expire)."""
    t0 = time.time()
    sent = 0
    while time.time() - t0 < budget:
        if vm.proc.poll() is not None:
            return
        if press_ret and sent < 6 and 15 <= time.time() - t0 <= 50:
            vm.key("ret")
            sent += 1
        time.sleep(5)
    log("budget %ds expired; stopping qemu" % budget)
    vm.stop()


def main() -> int:
    if VERSION not in WALLPAPER:
        raise SystemExit("VERSION must be 14, 15 or 26 (got %r)" % VERSION)
    WORK.mkdir(parents=True, exist_ok=True)
    wp_name = WALLPAPER[VERSION]

    # boot.img with the picker enabled for the Recovery phase, and the slim boot.img (SIP +
    # authenticated-root off, amfi_get_out_of_my_way=1) for the two normal-system phases
    # The Recovery phase uses the stock CSR value (only the picker enabled): the Sonoma Recovery DMG
    # booted to a prohibited sign with csr-active-config=0x87f in the picker image. The two normal
    # system phases use the CSR-patched image.
    patch_boot(BOOT, WORK / "boot-picker.img", picker=True)
    patch_boot(BOOT, WORK / "boot-slim.img")
    recovery_raw = prepare_recovery()

    # ---------------- Phase A: Recovery stages the slim daemon + payloads ----------------
    log("Phase A: boot patched Recovery and stage the slim daemon")
    stage_share("A", wp_name)
    vars_a = write_vars("macos.vars.A")
    vm = VM("A", vars_a, recovery_raw=recovery_raw)
    # OpenCore's built-in text picker is a dark frame (mean < 60) at 1920x1080; item 1
    # "macOS Base System (external)" is highlighted by default. wait_marker keeps pressing Return
    # while the share log is empty and the frame is dark, so no separate picker wait is needed.
    txt = wait_marker("STAGE_SLIM_STAGE-DONE", BOOT_TIMEOUT, vm, press_ret=True)
    (WORK / "phaseA.log").write_text(txt)
    if "STAGE_SLIM_STAGE-DONE" not in txt:
        vm.screendump(WORK / "phaseA-fail.png")
        vm.stop()
        raise SystemExit("Phase A: Recovery never staged the slim daemon")
    log("Phase A: staged")
    boot_until_off(vm, 180, press_ret=False)
    vm.stop()

    # ---------------- Phase B: boot source disk, slim.sh runs, guest powers off ----------------
    # Phase A's Recovery wrote csr-active-config (csrutil disable) into this vars file's NVRAM; the
    # normal-system phases keep using the same file so SIP stays disabled and boot-args persist.
    log("Phase B: boot source disk, slim in guest")
    vars_b = vars_a
    vm = VM("B", vars_b)
    boot_until_off(vm, BOOT_TIMEOUT + 900)
    vm.stop()
    log("Phase B: guest powered off")

    # ---------------- Phase C: boot slimmed snapshot, set wallpaper via JXA ----------------
    # slim.sh armed /Library/LaunchDaemons/org.easyvm.final.plist in Phase B. On this boot (run 1)
    # final.sh sets the wallpaper as user 501, reclaims Data and powers off, leaving the daemon armed.
    log("Phase C: boot slimmed snapshot, set the wallpaper (run 1) and reclaim")
    vars_c = vars_a
    vm = VM("C", vars_c)
    boot_until_off(vm, BOOT_TIMEOUT, press_ret=False)
    vm.stop()
    log("Phase C: guest powered off")

    # ---------------- Phase D: second boot, final.sh sets the wallpaper again (state change) ----------------
    # WallpaperAgent only rebuilds the wallpaper when it sees a state change; an Index.plist already
    # in place at boot is "unchanged" and the desktop stays black on 14/26. final.sh run 2 sets it
    # again after the session is ready, so the wallpaper paints; the host screenshots it, then sends
    # ACPI powerdown and final.sh's run 2 cleans itself up.
    log("Phase D: boot the slimmed disk again to paint the wallpaper")
    vm = VM("D", vars_a)
    ref = json.loads((ASSETS / "wallpapers" / "reference_thumb.json").read_text())[VERSION]
    ok = False
    diff = 999.0
    shot = None
    t0 = time.time()
    sent = 0
    while time.time() - t0 < BOOT_TIMEOUT:
        if vm.proc.poll() is not None:
            break
        el = time.time() - t0
        if sent < 6 and 15 <= el <= 50:
            vm.key("ret")
            sent += 1
        if el > 40:
            f = WORK / "screenshot.png"
            if vm.screendump(f):
                for attempt in range(4):
                    try:
                        shot = f.read_bytes()
                        diff = thumb_diff(shot, ref)
                        break
                    except Exception as e:  # noqa: BLE001
                        log("phase D screenshot read retry %d: %s" % (attempt + 1, str(e)[:60]))
                        time.sleep(1)
                else:
                    continue
                if diff < 12.0:
                    ok = True
                    log("wallpaper diff vs %s reference: %.1f -> verified (phase D)" % (VERSION, diff))
                    break
                if int(el) % 30 < 10:
                    log("phase D wallpaper diff vs %s reference: %.1f" % (VERSION, diff))
        time.sleep(10)
    if not ok:
        log("wallpaper diff vs %s reference: %.1f (not verified)" % (VERSION, diff))
        if shot is None:
            vm.screendump(WORK / "screenshot.png")
    # give final.sh run 2 time to clean itself up, then graceful ACPI powerdown
    t1 = time.time()
    while time.time() - t1 < 40 and vm.proc.poll() is None:
        time.sleep(2)
    try:
        if vm.q is not None and vm.proc.poll() is None:
            vm.q.sendall(b'{"execute":"system_powerdown"}\n')
            vm.q.recv(4096)
    except Exception:
        pass
    t1 = time.time()
    while time.time() - t1 < 120 and vm.proc.poll() is None:
        time.sleep(2)
    vm.stop()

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
        print("::warning::the slimmed macOS %s desktop did not match the %s wallpaper (diff %.1f)"
              % (VERSION, wp_name, diff))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print("::error::%s" % e)
        sys.exit(1)

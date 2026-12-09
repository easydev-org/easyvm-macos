#!/usr/bin/env python3
"""SYSTEM-LEVEL DEBLOAT: the full two-boot experiment, end to end, on the PUBLISHED disk.

= THE THREE ACTS, BECAUSE THE TOOLS LIVE IN DIFFERENT PLACES ==========================
#
#   A  Recovery:   csrutil disable + csrutil authenticated-root disable   (ONLY Settable in Recovery)
#   B  Installed:  mount the System volume WRITABLE, delete bloat, /usr/sbin/bless --create-snapshot
#                  (bless is ONLY in a full macOS, NOT in Recovery - MEASURED on both probes)
#   C  Installed:  reboot on the re-blessed system; prove agent + sw_vers + desktop; MEASURE the disk.
#
# This script drives all three from the host through the SAME agent channel the upgrade leg uses:
# it boots Recovery for A (marker DEBLOAT-UNSEAL), stops it, boots the installed disk for B, and boots
# it once more for C. It does NOT publish (out/publish empty).
#
# = WHAT IT DELETES, AND WHY ONLY THAT =================================================
#
# The measured facts: System volume 10.3 GB = PrivateFrameworks 2.7 + Frameworks .67 + CoreServices .5
# + dyld cryptex 3.3 + ... i.e. mostly IRREPLACEABLE runtime. The genuinely-removable bloat is:
#   /System/Library/Desktop Pictures  (642 MB - wallpapers a headless VM never shows)
#   /System/Library/Templates         (635 MB - Pages/Numbers/Mail templates)
#   /System/Applications/Chess.app, Stocks, Home, TV, Music, News, Podcasts, ... (NOT Safari/Finder/
#     Terminal/System Settings - those keep the desktop usable)
#   /System/Library/LinguisticData non-en/zh, /System/Library/AssetsV2 voice assets (best-effort)
# We delete a CONSERVATIVE, evidence-backed set and measure the win; the framework trees are never
# touched, so the system must still boot. A failure to boot is itself the experiment's answer.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import pathlib
import shutil
import sys

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(STEPS.parent.parent))
sys.path.insert(0, str(STEPS))

BOOT_BUDGET = 25 * 60
AGENT_BUDGET = 25 * 60
UNSEAL_BUDGET = 15 * 60


def _load_install():
    spec = importlib.util.spec_from_file_location("easyvm_install14", str(STEPS / "install.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def boot_args(disk, boot, rom, variables):
    return [
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        "-cpu", ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
                 "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
                 "+xsaveopt,+xgetbv1,+movbe,+rdrand,check"),
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        "-drive", "if=pflash,format=raw,readonly=on,file=macos.rom",
        "-drive", "if=pflash,format=raw,file=macos.vars",
        "-drive", "file=boot.img,format=raw,if=none,id=oc",
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        "-drive", "file=disk.raw,if=none,format=raw,id=target,discard=unmap",
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


async def wait_agent(vm, step, work, label, budget_sec):
    from easyvm import EasyVMError
    n = 0
    start = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - start < budget_sec:
        n += 1
        try:
            r = await vm.agent("/healthz", timeout=20)
            if r.status == 200 and (r.output or "").strip():
                log_step("%s: agent answered /healthz" % label, (r.output or "")[:80])
                return True
        except EasyVMError as e:
            if n % 4 == 1:
                log_step("%s waiting for agent" % label, str(e)[:100])
        except Exception:
            pass
        await asyncio.sleep(15)
    return False


async def exec_sh(vm, sh, timeout):
    r = await vm.agent("/exec", body={"sh": sh}, timeout=timeout)
    return int(r.status or 0), (r.output or "")


# = ACT B: mount the System volume writable (several variants - the VM's exact knob is measured),
#   delete the conservative bloat set, then re-bless a snapshot. Prints what it did.
ACT_B = r"""
echo "===== BEFORE: seal state ====="
csrutil status 2>&1 | head -1; csrutil authenticated-root status 2>&1 | head -1
echo "===== System volume device (robust: the sN whose Role is System) ====="
/usr/sbin/diskutil apfs list 2>&1 | grep -iE 'APFS Volume Disk|Role|Sealed' | head -30
# the apfs list prints "APFS Volume Disk (Role):   disk2s4 (System)"; take the s-number right before
# "(System)". awk over the whole line is more robust than tracking the previous line.
SYSDEV=$(/usr/sbin/diskutil apfs list 2>/dev/null | sed -nE 's#.*(disk[0-9]+s[0-9]+).*\(System\).*#/dev/\1#p' | head -1)
if [ -z "$SYSDEV" ]; then
    SYSDEV=$(/usr/sbin/diskutil apfs list 2>/dev/null | grep -i '(System)' | sed -nE 's#.*(disk[0-9]+s[0-9]+).*#/dev/\1#p' | head -1)
fi
if [ -z "$SYSDEV" ]; then
    # last resort: the APFS volume whose role is System in diskutil info of each sN
    for d in /dev/disk*s*; do
        case "$d" in *s[0-9]) ;; *) continue ;; esac
        if /usr/sbin/diskutil info "$d" 2>/dev/null | grep -qi 'APFS.*System'; then SYSDEV="$d"; break; fi
    done
fi
echo "SYSDEV=$SYSDEV"
echo "===== show what the System volume really is ====="
[ -n "$SYSDEV" ] && /usr/sbin/diskutil info "$SYSDEV" 2>&1 | grep -iE 'Device Node|Volume Name|Mounted|File System|APFS' | head -10
MNT=/System/Volumes/Update/mnt1
mkdir -p "$MNT"
echo "===== mount the live System volume read-write at the shadow mount ====="
if [ -n "$SYSDEV" ]; then
    # Apple's own update flow mounts the System volume nobrowse; with authenticated-root OFF this
    # succeeds read-write. Try the canonical forms in order.
    /sbin/mount -o nobrowse -t apfs "$SYSDEV" "$MNT" 2>&1; echo "mount nobrowse rc=$?"
    mount | grep mnt1 | head -2
    if ! mount | grep -q mnt1; then
        /sbin/mount_apfs -o nobrowse "$SYSDEV" "$MNT" 2>&1; echo "mount_apfs nobrowse rc=$?"
    fi
    if ! mount | grep -q mnt1; then
        /sbin/mount -o nobrowse,rw -t apfs "$SYSDEV" "$MNT" 2>&1; echo "mount nobrowse,rw rc=$?"
    fi
fi
echo "===== is it writable now? ====="
( touch "$MNT/.easyvm-wtest" 2>&1 && echo "WRITABLE" && rm -f "$MNT/.easyvm-wtest" ) || echo "NOT_WRITABLE"
echo "===== audit sizes before delete ====="
du -sm "$MNT/System/Library/Desktop Pictures" 2>&1 | tail -1
du -sm "$MNT/System/Library/Templates" 2>&1 | tail -1
du -sm "$MNT/System/Applications" 2>&1 | tail -1
echo "===== delete the conservative bloat set (only if the mount is writable) ====="
if [ -d "$MNT/System" ] && ( touch "$MNT/.easyvm-wtest2" 2>/dev/null && rm -f "$MNT/.easyvm-wtest2" ); then
  rm -rf "$MNT/System/Library/Desktop Pictures" 2>&1 && echo "DEL wallpapers" || echo "DEL wallpapers FAILED"
  rm -rf "$MNT/System/Library/Templates" 2>&1 && echo "DEL templates" || echo "DEL templates FAILED"
  for app in Chess Stocks Home TV Music News Podcasts VoiceMemos Books Reminders Contact; do
    [ -d "$MNT/System/Applications/$app.app" ] && rm -rf "$MNT/System/Applications/$app.app" 2>&1 && echo "DEL app $app"
  done
  du -sm "$MNT/System/Applications" 2>&1 | tail -1
  echo "===== re-bless a snapshot of the modified system ====="
  # MEASURED: `bless --folder … --create-snapshot` fails "Can't use snapshot options without
  # --bootefi", and `--folder` is unsupported on some Intel targets. The working form (superuser
  # 1715785, highest-voted answer) is --mount <CoreServices> --setBoot --create-snapshot. Try that
  # first, then the --bootefi folder form as a fallback.
  /usr/sbin/bless --mount "$MNT/System/Library/CoreServices" --setBoot --create-snapshot 2>&1; echo "BLESS(mount,setBoot) rc=$?"
  if [ "$?" -ne 0 ] || ! /usr/sbin/bless --getBoot 2>/dev/null | grep -q "$MNT"; then
      /usr/sbin/bless --folder "$MNT/System/Library/CoreServices" --bootefi --create-snapshot 2>&1; echo "BLESS(folder,bootefi) rc=$?"
  fi
  echo "===== what snapshot is now the root snapshot? ====="
  /usr/sbin/diskutil apfs listsnapshots "$SYSDEV" 2>&1 | head -20
  echo "===== DROP THE OLD SNAPSHOTS: their blocks keep the deleted bytes alive ====="
  # APFS snapshots SHARE blocks: deleting a file while an older snapshot still references it frees
  # NOTHING. The new bless snapshot is the boot target; the OLD com.apple.os.update-* snapshot still
  # pins every deleted block. Delete every snapshot EXCEPT the new bless one so the space is reclaimed.
  # MEASURED: after delete+bless but WITH the old snapshot, / used stayed 9.6 GiB (the deletions were
  # invisible); this is the step that makes them count.
  KEEP=""
  for u in $(/usr/sbin/diskutil apfs listsnapshots "$SYSDEV" 2>/dev/null | sed -nE 's/^\+-- ([0-9A-F-]{36})$/\1/p'); do
      nm=$(/usr/sbin/diskutil apfs listsnapshots "$SYSDEV" 2>/dev/null | awk -v u="$u" '$0 ~ u {f=1} f && /Name:/ {print $2; exit}')
      case "$nm" in
          com.apple.bless*) KEEP="$u"; echo "keep bless snapshot $u ($nm)" ;;
          *) echo "delete old snapshot $u ($nm)"; /usr/sbin/diskutil apfs deleteSnapshot "$SYSDEV" -uuid "$u" 2>&1 ;;
      esac
  done
  echo "kept=$KEEP"
  /usr/sbin/diskutil apfs listsnapshots "$SYSDEV" 2>&1 | head -20
else
  echo "NO $MNT/System - mount failed, nothing deleted"
fi
echo ACT_B_DONE
"""

# = ACT C cleanup: after re-bless, shed the (now unneeded) install/app caches so the disk is small.
ACT_C = r"""
echo "===== AFTER: seal + version ====="
sw_vers
csrutil authenticated-root status 2>&1 | head -1
df -h / | tail -1
echo ACT_C_DONE
"""


async def run(vm, work):
    inst = _load_install()
    disk = work / "disk.raw"
    recovery = work / "recovery.dmg"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (disk, recovery, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))
    variables_pristine = work / "macos.vars.pristine"
    if not variables_pristine.exists():
        await asyncio.to_thread(shutil.copyfile, variables, variables_pristine)

    before_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
    log_step("DEBLOAT: start", "published disk allocates %d MiB before" % before_mib)

    # ---------- ACT A: Recovery unseal ----------
    share = await inst.stage_files(vm, work)
    daemon_work = os.environ.get("EASYVM_DAEMON_WORK") or str(work)
    ninep_dir = daemon_work.rstrip("/") + "/installstate"
    pristine = work / "recovery-pristine.dmg"
    if not pristine.exists():
        await asyncio.to_thread(shutil.copyfile, recovery, pristine)
    await asyncio.to_thread(inst.patch_image, str(recovery))
    boot_probe = work / "boot-debloat.img"
    await asyncio.to_thread(inst.make_picker_boot, boot, boot_probe)
    await asyncio.to_thread(shutil.copyfile, variables_pristine, variables)
    (share / "DEBLOAT-UNSEAL").write_text("1\n")

    log_step("ACT A: boot Recovery to turn OFF sip + authenticated-root")
    async with budget(BOOT_BUDGET, "boot Recovery for unseal") as step:
        await inst.safe_launch(vm, disk=str(disk),
                               args=inst.install_args(str(disk), str(recovery), str(boot_probe),
                                                       str(rom), str(variables), ninep_dir),
                               overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    # pick macOS Base System (same geometry as install.py's Phase C); tolerate a picker that never
    # draws by pressing Return (the unseal branch then still runs)
    import io
    import numpy as np
    from PIL import Image
    picked = False
    deadline = asyncio.get_event_loop().time() + 300
    while asyncio.get_event_loop().time() < deadline:
        try:
            fr = await vm.screenshot()
            arr = np.asarray(Image.open(io.BytesIO(fr.png)).convert("L"), dtype=np.uint8)
            mean = float(arr.mean())
            h, w = arr.shape
            if w >= 1200 and 0.3 < mean < 60.0:
                sx, sy = w / 1920.0, h / 1080.0
                await vm.click(int(885 * sx), int(543 * sy))
                await asyncio.sleep(2)
                await vm.key("ret")
                picked = True
                log_step("ACT A: selected macOS Base System", "mean %.1f" % mean)
                break
        except Exception:
            pass
        await asyncio.sleep(3)
    if not picked:
        log_step("ACT A: picker not detected, pressing Return")
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)
    async with budget(UNSEAL_BUDGET, "the unseal pass") as step:
        await inst.wait_for_marker(share, step, "DEBLOAT-UNSEAL-DONE")
    try:
        unseal = (share / "debloat-unseal.txt").read_text(errors="replace")
    except OSError:
        unseal = ""
    for line in unseal.splitlines():
        print(line, flush=True)
    log_step("ACT A DONE: unseal result above", "")
    # DO NOT hard-kill qemu here: the unseal branch already ran `shutdown -h now` from inside Recovery
    # so the Preboot boot-flag write FLUSHES. Wait for the daemon to report the machine gone, which
    # proves it powered off cleanly (a kill would risk the very lost write we are avoiding).
    await inst.wait_absent(vm, budget_sec=180)
    try:
        await vm.stop()
    except Exception:
        pass

    # ---------- ACT B: installed macOS, mount writable, delete, re-bless ----------
    log_step("ACT B: boot the installed macOS and debloat its sealed System volume")
    async with budget(BOOT_BUDGET, "boot the installed disk for debloat") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    async with budget(AGENT_BUDGET, "agent for debloat") as step:
        if not await wait_agent(vm, step, work, "ACT B", AGENT_BUDGET):
            raise SystemExit("the agent never answered for ACT B; the unseal may have broken boot")
    _, b = await exec_sh(vm, ACT_B, 900)
    for line in b.splitlines():
        print(line, flush=True)
    log_step("ACT B DONE: debloat result above", "")
    try:
        await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
        await asyncio.sleep(5)
    except Exception:
        pass
    try:
        await vm.stop()
    except Exception:
        pass

    # ---------- ACT C: reboot the re-blessed system and verify it still boots ----------
    log_step("ACT C: reboot the re-blessed system to prove it still boots + measure")
    async with budget(BOOT_BUDGET, "boot the debloated disk") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    booted = False
    async with budget(AGENT_BUDGET, "agent after debloat") as step:
        booted = await wait_agent(vm, step, work, "ACT C", AGENT_BUDGET)
    if booted:
        _, c = await exec_sh(vm, ACT_C, 120)
        for line in c.splitlines():
            print(line, flush=True)
        try:
            fr = await vm.screenshot()
            (work / "debloat-desktop.png").write_bytes(fr.png)
        except Exception:
            pass
        log_step("ACT C PASSED: the debloated system still boots and runs the agent", "")
    else:
        log_step("ACT C FAILED: the debloated system did NOT boot - that is the experiment's answer",
                 "debloat is not viable at this depth")
    try:
        await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
        await asyncio.sleep(5)
    except Exception:
        pass
    try:
        await vm.stop()
    except Exception:
        pass

    # ---------- ACT D: Recovery drops the OLD sealed snapshot so the freed blocks return ----------
    log_step("ACT D: boot Recovery to DELETE the old sealed snapshot (the running system cannot)")
    # re-patch (recovery.dmg was patched once; patch is idempotent-checked inside patch_image, but we
    # already have the pristine copy - restore then re-patch to be safe across the two Recovery boots)
    await asyncio.to_thread(shutil.copyfile, pristine, recovery)
    await asyncio.to_thread(inst.patch_image, str(recovery))
    await asyncio.to_thread(shutil.copyfile, variables_pristine, variables)
    (share / "DEBLOAT-DROP").write_text("1\n")
    async with budget(BOOT_BUDGET, "boot Recovery to drop the old snapshot") as step:
        await inst.safe_launch(vm, disk=str(disk),
                               args=inst.install_args(str(disk), str(recovery), str(boot_probe),
                                                       str(rom), str(variables), ninep_dir),
                               overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    picked = False
    deadline = asyncio.get_event_loop().time() + 300
    while asyncio.get_event_loop().time() < deadline:
        try:
            fr = await vm.screenshot()
            arr = np.asarray(Image.open(io.BytesIO(fr.png)).convert("L"), dtype=np.uint8)
            mean = float(arr.mean())
            h, w = arr.shape
            if w >= 1200 and 0.3 < mean < 60.0:
                sx, sy = w / 1920.0, h / 1080.0
                await vm.click(int(885 * sx), int(543 * sy))
                await asyncio.sleep(2)
                await vm.key("ret")
                picked = True
                break
        except Exception:
            pass
        await asyncio.sleep(3)
    if not picked:
        for _ in range(6):
            await vm.key("ret")
            await asyncio.sleep(5)
    # ACT D must not sink the whole run: if the drop does not finish in time, dump whatever the guest
    # wrote and STILL do ACT E (final boot + measure) so we learn whether the system survives.
    drop_timed_out = False
    try:
        async with budget(10 * 60, "the drop pass") as step:
            await inst.wait_for_marker(share, step, "DEBLOAT-DROP-DONE")
    except StepTimeout:
        drop_timed_out = True
        log_step("ACT D: drop pass timed out - reading partial output and continuing", "")
    try:
        drop = (share / "debloat-drop.txt").read_text(errors="replace")
    except OSError:
        drop = ""
    for line in drop.splitlines():
        print(line, flush=True)
    log_step("ACT D DONE: snapshot-drop result above", "timed_out=%s" % drop_timed_out)
    await inst.wait_absent(vm, budget_sec=180)
    try:
        await vm.stop()
    except Exception:
        pass

    # ---------- ACT E: final boot to prove the dropped-snapshot system still boots + measure ----------
    log_step("ACT E: final boot after the old snapshot is dropped")
    async with budget(BOOT_BUDGET, "final boot after drop") as step:
        await vm.launch(disk=str(disk), args=boot_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    for _ in range(6):
        await vm.key("ret")
        await asyncio.sleep(5)
    final_ok = False
    async with budget(AGENT_BUDGET, "agent after drop") as step:
        final_ok = await wait_agent(vm, step, work, "ACT E", AGENT_BUDGET)
    if final_ok:
        _, e = await exec_sh(vm, ACT_C, 120)
        for line in e.splitlines():
            print(line, flush=True)
        log_step("ACT E PASSED: system still boots after the old snapshot was dropped", "")
    else:
        log_step("ACT E FAILED: system no longer boots after dropping the old snapshot", "")
    try:
        await vm.agent("/shutdown", body={"mode": "powerdown"}, timeout=30)
        await asyncio.sleep(5)
    except Exception:
        pass
    try:
        await vm.stop()
    except Exception:
        pass

    # ---------- measure ----------
    try:
        import subprocess
        subprocess.run(["fallocate", "--dig-holes", str(disk)], timeout=600, check=False)
        after_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        log_step("DEBLOAT MEASURE",
                 "allocated %d -> %d MiB (saved %d MiB, %.2f GiB), boot_ok=%s final_ok=%s"
                 % (before_mib, after_mib, before_mib - after_mib,
                    (before_mib - after_mib) / 1024.0, booted, final_ok))
    except Exception as e:
        log_step("measure failed", str(e)[:120])


async def main():
    work = pathlib.Path(os.environ.get("EASYVM_WORK", ".")).resolve()
    base = os.environ.get("EASYVM_DAEMON", "http://daemon:8080")
    vm = AsyncEasyVM(base=base, work=str(work))
    try:
        await run(vm, work)
    except StepTimeout as exc:
        print("STEP TIMEOUT: %s" % exc, flush=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

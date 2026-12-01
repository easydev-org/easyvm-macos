#!/usr/bin/env python3
"""macos 15 — the SSH stage: the Setup Assistant, a first login, and Remote Login turned on.

= THIS IS `ssh.walk` AS A LIST OF PAGES, EACH ANSWERED EXACTLY ONCE ===================

The walk it ports drives fourteen wizard panes and then a login. Every pane has the same shape:

    WAIT for the pane's own title, ONCE, in a budget that is a real deadline.
    THEN press the one or two things that pane needs, at ABSOLUTE 1920x1080 coordinates.

A PAGE THAT NEVER ARRIVES IS THE END OF THE LEG. There is no `except StepTimeout` in this file: the
runner encodes the mp4 and stops the machine, and the last logged step names the pane it wanted.

= WHY EACH PANE IS A PICTURE AND NOT A WORD TEST ======================================

MEASURED on the frames this repository keeps: OCR reads `CD or DVD` as `CD or DUD`, drops the whole
line on some frames, and invents text depending on the crop. A pane test that can return '' is a test
that can time a working leg out. Every pane here is therefore a reference picture over its own
rectangle, the same rule the install stage follows - and each picture is the pane's TITLE AREA, which
is the one part of it that does not move when a list scrolls or a spinner turns.

= THE COORDINATES ARE THE WALK'S, AND THEY WERE MEASURED THERE ========================

Every `(x, y)` below is copied from `15/steps/ssh.walk`, where each one carries a comment saying which
frame it came from and what went wrong when it was wrong. They are NOT re-derived here: this port
answers the same panes with the same presses, and a coordinate that is wrong is wrong in both places
and should be fixed in both.

= THE ORDER OF THE PANES =============================================================

MEASURED twice from the recordings (runs 45773302724 and 45791461278), the same order every time:

    country -> transfer -> spoken languages -> accessibility -> privacy -> account ->
    apple sheet -> terms -> location -> time zone -> analytics -> screen time -> look -> update
    -> migration -> login -> (first-login licence) -> desktop -> Settings -> Remote Login

THE WIZARD IS FIXED, SO IT IS WRITTEN AS ONE - one page per step, no loop. The loop the walk
replaced re-ran seventeen OCR checks on every pass; a linear sequence has no such cost.
"""

from __future__ import annotations

import asyncio
import os
import pathlib

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm import SSH
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent

import sys as _sys
_sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib import walk  # noqa: E402

# = THE BUDGETS =========================================================================

BOOT_BUDGET = 30 * 60        # OpenCore, the picker and the boot to the first pane
PANE_BUDGET = 5 * 60         # one wizard pane arriving after the one before was answered
WIZARD_BUDGET = 120 * 60     # the whole assistant, from the first pane to the desktop
SSHD_BUDGET = 10 * 60        # Remote Login switched on until ssh answers
DISK_GB = 128                # BY INSTRUCTION, the same as every other leg

SETTLE_SCALE = float(os.environ.get("EASYVM_SETTLE_SCALE", "1") or 1)

# = THE RECTANGLES, ONE PER PANE, EACH MEASURED =========================================

# EACH IS THE PANE'S TITLE ROW, NOT THE WHOLE CARD. MEASURED: a wizard card is ~800 px wide and its
# title sits centred near the top of it, while the body below carries a list that scrolls to whatever
# row is selected and a spinner that turns. Comparing the title row is what makes two panes of the same
# wizard tell apart; comparing the card does not, because they all share it.
COUNTRY_RECT = (759, 306, 1158, 723)
TRANSFER_RECT = (648, 318, 1270, 681)
LANGUAGES_RECT = (724, 309, 1194, 709)
ACCESSIBILITY_RECT = (635, 309, 1284, 649)
PRIVACY_RECT = (716, 317, 1198, 693)
ACCOUNT_RECT = (646, 306, 1272, 617)
APPLE_RECT = (631, 324, 1281, 778)
TERMS_RECT = (632, 306, 1287, 752)
LOCATION_RECT = (722, 313, 1197, 605)
TIMEZONE_RECT = (722, 417, 1193, 662)
ANALYTICS_RECT = (693, 314, 1226, 677)
SCREENTIME_RECT = (729, 306, 1190, 713)
LOOK_RECT = (626, 306, 1289, 646)
UPDATE_RECT = (628, 311, 1291, 501)
LICENCE_RECT = (600, 200, 1320, 300)
WELCOME_RECT = (640, 480, 1290, 600)        # `Welcome to Mac`, between the wizard and the desktop
DESKTOP_RECT = (0, 0, 1920, 40)            # the menu bar; a Finder menu is what says "desktop"
SETTINGS_RECT = (590, 290, 1350, 690)       # System Settings, with its sidebar
REMOTE_LOGIN_RECT = (750, 330, 1200, 390)   # the Remote Login sheet's two-line header
# THE SHEET WITH THE SWITCH ON - the row macOS draws listing who may log in.
REMOTE_LOGIN_ON_RECT = (750, 400, 1200, 520)

PAGE_THRESHOLD = 0.01
PIXEL_THRESHOLD = 0.15

# = THE PRESSES, EVERY ONE FROM `ssh.walk` ==============================================

# THE COUNTRY PANE: click the list, type the country, press Continue.
COUNTRY_FIELD = (900, 500)
COUNTRY_CONTINUE = (1306, 810)

TRANSFER_NOT_NOW = (825, 669)
TRANSFER_CONTINUE = (1306, 810)

LANGUAGES_CONTINUE = (1306, 810)

ACCESSIBILITY_NOT_NOW = (1306, 806)

PRIVACY_CONTINUE = (1306, 810)

ACCOUNT_NAME_FIELD = (945, 447)
ACCOUNT_PASSWORD_FIELD = (850, 531)
ACCOUNT_VERIFY_FIELD = (1086, 531)
ACCOUNT_CONTINUE = (1306, 810)
ACCOUNT_SKIP_WAIT = 180        # the account is created on the guest; MEASURED, long

APPLE_SET_UP_LATER = (615, 808)
APPLE_SHEET_SKIP = (1018, 641)

TERMS_CONTINUE = (1298, 806)
TERMS_SHEET_AGREE = (1019, 616)

LOCATION_CONTINUE = (1306, 810)
LOCATION_DONT_USE = (960, 632)

TIMEZONE_CONTINUE = (1306, 806)

ANALYTICS_SHARE_OFF = (808, 513)       # MEASURED: the checkbox, then Continue
ANALYTICS_CONTINUE = (1306, 810)

SCREENTIME_SET_UP_LATER = (619, 806)

LOOK_CONTINUE = (1299, 810)

UPDATE_CONTINUE = (1306, 810)

MIGRATION_NOT_NOW = (606, 808)

LOGIN_PASSWORD_FIELD = (965, 981)

LICENCE_AGREE_FIRST_LOGIN = (1307, 805)

SETTINGS_SEARCH = (715, 267)
REMOTE_LOGIN_RESULT = (677, 335)       # the `Remote login` row, MEASURED: not 303 (that is Sharing)
REMOTE_LOGIN_SWITCH = (1145, 353)
REMOTE_LOGIN_SHEET_CLOSE = (1145, 679)
REMOTE_LOGIN_OFF_WORDS = (726, 300, 1200, 715)


def diff_from(frame, name: str) -> float:
    """HOW FAR THIS FRAME IS FROM ONE PANE'S PICTURE, over that pane's own rectangle."""
    rect = {
        "country": COUNTRY_RECT,
        "transfer": TRANSFER_RECT,
        "languages": LANGUAGES_RECT,
        "accessibility": ACCESSIBILITY_RECT,
        "privacy": PRIVACY_RECT,
        "account": ACCOUNT_RECT,
        "apple": APPLE_RECT,
        "terms": TERMS_RECT,
        "location": LOCATION_RECT,
        "timezone": TIMEZONE_RECT,
        "analytics": ANALYTICS_RECT,
        "screentime": SCREENTIME_RECT,
        "look": LOOK_RECT,
        "update": UPDATE_RECT,
        "licence": LICENCE_RECT,
        "welcome": WELCOME_RECT,
        "desktop": DESKTOP_RECT,
        "settings": SETTINGS_RECT,
        "remote-login": REMOTE_LOGIN_RECT,
        "remote-login-on": REMOTE_LOGIN_ON_RECT,
    }[name]
    return walk.one_picture(frame, STEPS / ("reference/page-%s.png" % name), rect,
                            threshold=PIXEL_THRESHOLD)


def install_args(disk: str, boot: str, rom: str, variables: str) -> list[str]:
    """THE FINISHED DISK'S OWN BOOT, copied from `ssh.walk`'s `boot` step.

    NO RECOVERY IMAGE: this stage boots the disk the install stage published, so the media are the
    firmware, OpenCore's `boot.img` and the target. `bootindex=0` on `boot.img` and `1` on the disk is
    the walk's own order - OpenCore is what loads macOS, and it is what draws the picker the first
    step lets through.

    `-m 12288` IS NOT COPIED CASUALLY. MEASURED on run 45207826684: a macOS boot that omitted it got
    qemu's 128 MiB default and could not build its boot ramdisk.

    `discard=unmap,detect-zeroes=unmap` ON THE TARGET IS NOT DECORATION. The guest deletes its
    hibernation image and its local snapshots, and this is what turns those deletes into holes the
    publish step can drop - MEASURED at 13.8 GB of product between a run that had it and one that did
    not. `overlay` is false for the same reason: a diff flattened onto a base is never smaller than
    the base.
    """
    return [
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        "-cpu", ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
                 "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
                 "+xsaveopt,+xgetbv1,+movbe,+rdrand,check"),
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        "-drive", "if=pflash,format=raw,readonly=on,file=%s" % rom,
        "-drive", "if=pflash,format=raw,file=%s" % variables,
        "-drive", "file=%s,format=raw,if=none,id=oc" % boot,
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        "-drive", "file=%s,if=none,format=raw,discard=unmap,detect-zeroes=unmap,id=target" % disk,
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        # THE SAME DEVICE THE INSTALL STAGE MEASURED. The resolution is not the device's to choose:
        # it is `UEFI.Output.Resolution = 1920x1080@32` in OpenCore's config.plist inside boot.img.
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


async def press(vm: AsyncEasyVM, point, settle: float = 2.0) -> None:
    """One click, then the pause the wizard needs before it accepts the next one."""
    await vm.click(*point)
    await asyncio.sleep(settle * SETTLE_SCALE)


async def answer_pane(vm: AsyncEasyVM, name: str, work, presses) -> None:
    """WAIT FOR ONE PANE BY ITS PICTURE, THEN MAKE ITS OWN PRESSES.

    The wait is the whole point: every press below is meaningless until its pane is on screen, and a
    press into the previous pane is how a wizard gets an answer meant for a page it has left.
    """
    log_step("  wait for `%s`" % name)
    async with budget(PANE_BUDGET, "the %s pane" % name) as wait:
        await walk.wait_for_page(wait, vm, name, lambda f, n=name: diff_from(f, n), work)
    log_step("  answer `%s`" % name)
    await presses()


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))
    if not disk.exists():
        raise SystemExit(
            "no %s at %s - this stage continues from the INSTALLED disk, and the stage that pulls it "
            "wrote nothing" % (disk.name, disk))

    out = work / os.environ.get("out", "macos15-ssh.raw")
    user = os.environ.get("user", "vmuser")
    password = os.environ.get("password", "admin1")
    creds = SSH(user=user, password=password)

    log_step("boot the installed disk", "%s -> %s" % (disk.name, out.name))
    async with budget(BOOT_BUDGET, "boot the installed disk") as step:
        await vm.launch(disk=str(disk),
                        args=install_args(str(disk), str(boot), str(rom), str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET, ssh=creds)
        step.note("qemu answered")
    await walk.record(vm, work)

    try:
        # = THE OPENCORE PICKER, IF IT IS UP. MEASURED on run 45931943076: a disk written directly
        # reaches OpenCore's own picker with one entry (`[ main ]`) highlighted, and Return takes it.
        # Harmless when the picker is not there - a Return on a screen past the picker does nothing.
        log_step("1 - let the boot picker through, if it is up")
        await vm.key("ret")
        await asyncio.sleep(5 * SETTLE_SCALE)

        # = 2 - THE WIZARD, ONE PANE PER WAIT =============================================
        async def country():
            await press(vm, COUNTRY_FIELD, 2)
            await walk.type_into(vm, COUNTRY_FIELD, "united states")
            await asyncio.sleep(4 * SETTLE_SCALE)
            await press(vm, COUNTRY_CONTINUE, 10)

        await answer_pane(vm, "country", work, country)

        async def transfer():
            await press(vm, TRANSFER_NOT_NOW, 4)
            await press(vm, TRANSFER_CONTINUE, 10)

        await answer_pane(vm, "transfer", work, transfer)

        async def languages():
            await press(vm, LANGUAGES_CONTINUE, 10)

        await answer_pane(vm, "languages", work, languages)

        async def accessibility():
            await press(vm, ACCESSIBILITY_NOT_NOW, 12)

        await answer_pane(vm, "accessibility", work, accessibility)

        async def privacy():
            await press(vm, PRIVACY_CONTINUE, 10)

        await answer_pane(vm, "privacy", work, privacy)

        async def account():
            await press(vm, ACCOUNT_NAME_FIELD, 5)
            await asyncio.sleep(3 * SETTLE_SCALE)
            await walk.type_into(vm, ACCOUNT_NAME_FIELD, user)
            await asyncio.sleep(2 * SETTLE_SCALE)
            await press(vm, ACCOUNT_PASSWORD_FIELD, 5)
            await asyncio.sleep(3 * SETTLE_SCALE)
            await walk.type_into(vm, ACCOUNT_PASSWORD_FIELD, password)
            await asyncio.sleep(2 * SETTLE_SCALE)
            await press(vm, ACCOUNT_VERIFY_FIELD, 5)
            await asyncio.sleep(3 * SETTLE_SCALE)
            await walk.type_into(vm, ACCOUNT_VERIFY_FIELD, password)
            await asyncio.sleep(3 * SETTLE_SCALE)
            await press(vm, ACCOUNT_CONTINUE, 10)
            await asyncio.sleep(ACCOUNT_SKIP_WAIT * SETTLE_SCALE)

        await answer_pane(vm, "account", work, account)

        # THE APPLE ACCOUNT IS TWO PRESSES AND THE FIRST ONE WAS MISSING IN THE WALK: `Set Up Later`
        # raises a second sheet, and without the first click the sheet lands on top of every later
        # step. MEASURED on run 5's recording - it is that sheet from 13:08 to the end.
        log_step("  set the apple account up later")
        await press(vm, APPLE_SET_UP_LATER, 10)
        await answer_pane(vm, "apple", work, lambda: press(vm, APPLE_SHEET_SKIP, 10))

        async def terms():
            await press(vm, TERMS_CONTINUE, 8)
            await press(vm, TERMS_SHEET_AGREE, 10)

        await answer_pane(vm, "terms", work, terms)

        async def location():
            await press(vm, LOCATION_CONTINUE, 6)
            await press(vm, LOCATION_DONT_USE, 3)
            await vm.key("ret")
            await asyncio.sleep(6 * SETTLE_SCALE)

        await answer_pane(vm, "location", work, location)

        async def timezone():
            await press(vm, TIMEZONE_CONTINUE, 10)

        await answer_pane(vm, "timezone", work, timezone)

        async def analytics():
            await press(vm, ANALYTICS_SHARE_OFF, 3)
            await press(vm, ANALYTICS_CONTINUE, 10)

        await answer_pane(vm, "analytics", work, analytics)

        async def screentime():
            await press(vm, SCREENTIME_SET_UP_LATER, 8)

        await answer_pane(vm, "screentime", work, screentime)

        async def look():
            await press(vm, LOOK_CONTINUE, 12)

        await answer_pane(vm, "look", work, look)

        async def update():
            await press(vm, UPDATE_CONTINUE, 15)

        await answer_pane(vm, "update", work, update)

        # = `Welcome to Mac` IS A PAGE THE WALK DOES NOT NAME, AND IT SITS BETWEEN THE WIZARD AND
        # THE DESKTOP. MEASURED on this cluster by walking the wizard by hand: after the last pane's
        # Continue the guest draws a black screen with `Welcome to Mac` and a single `Continue` at
        # (960,974), and NOTHING happens until that is pressed. The walk went straight from its last
        # pane to `input esc`, so it waited on a desktop that could not appear.
        log_step("  `Welcome to Mac`")
        async with budget(PANE_BUDGET, "the Welcome to Mac page") as step:
            await walk.wait_for_page(step, vm, "welcome", lambda f: diff_from(f, "welcome"), work)
        await press(vm, (960, 974), 20)

        # = THE MIGRATION ASSISTANT IS A PANE NOBODY EXPECTED, AND ITS `Not now` IS AT THE BOTTOM
        # LEFT - no other pane in this wizard puts its forward control there. MEASURED from run 3's
        # recording (t=960s): without this the wizard stays open and Escape/Command-Q raise
        # `Do you want to shut down your computer? You haven't finished setting up macOS.`
        log_step("  skip the migration assistant")
        await press(vm, MIGRATION_NOT_NOW, 15)

        # = 3 - THE FIRST LOGIN. The wizard hands over to the login window; the password field is
        # measured at (965,981) on the 1920x1080 capture.
        log_step("3 - log in")
        await vm.key("esc")
        await asyncio.sleep(2 * SETTLE_SCALE)
        await press(vm, LOGIN_PASSWORD_FIELD, 2)
        await asyncio.sleep(2 * SETTLE_SCALE)
        await walk.type_into(vm, LOGIN_PASSWORD_FIELD, password)
        await vm.key("ret")
        await asyncio.sleep(20 * SETTLE_SCALE)

        # = THE OVERLAYS macOS PUTS UP ON A FIRST LOGIN. NO `meta_l+q` HERE: MEASURED on run 3, with
        # the wizard still open it raises `Do you want to shut down your computer?` and that sheet then
        # swallows every later click. Escape closes the "what's new" and notification overlays and
        # cannot shut the machine down.
        log_step("  dismiss the first-login overlays")
        for _ in range(3):
            await vm.key("esc")
            await asyncio.sleep(3 * SETTLE_SCALE)
            await press(vm, (1228, 826), 3)

        # = THE FIRST-LOGIN LICENCE. MEASURED: a SECOND Terms and Conditions sheet, different from the
        # wizard's own at step 8, and it blocks the desktop until `Agree` at (1307,805) is pressed.
        log_step("  wait for the first-login licence")
        await asyncio.sleep(30 * SETTLE_SCALE)
        await press(vm, LICENCE_AGREE_FIRST_LOGIN, 20)

        # = 4 - THE DESKTOP, which is the menu bar over a Finder menu.
        log_step("4 - the desktop")
        async with budget(PANE_BUDGET, "the desktop") as step:
            await walk.wait_for_page(step, vm, "desktop", lambda f: diff_from(f, "desktop"), work)
        # = THE KEYBOARD SETUP ASSISTANT IS UP ON A FIRST LOGIN, AND THE WALK DOES NOT KNOW IT.
        #
        # MEASURED on this cluster: the desktop arrives WITH a `Keyboard Setup Assistant` window on
        # it - `Your Apple device cannot be identified...` with `Quit` at (1221,823). It is modal
        # enough to take the keystrokes that open Spotlight, so it is closed first. `Quit`, not
        # `Continue`: the keyboard already works, and Continue opens a wizard of its own.
        log_step("  dismiss the Keyboard Setup Assistant, if it is up")
        await press(vm, (1221, 823), 4)
        await vm.key("esc")
        await asyncio.sleep(2 * SETTLE_SCALE)

        # = 5 - REMOTE LOGIN, THROUGH SYSTEM SETTINGS. The walk opens Spotlight, types the app's name,
        # opens it, searches `remote login`, clicks the result row and turns the switch on.
        log_step("5 - open System Settings")
        await vm.key("meta_l+spc")
        await asyncio.sleep(4 * SETTLE_SCALE)
        await asyncio.sleep(7 * SETTLE_SCALE)
        await walk.type_into(vm, (960, 300), "system settings")
        await vm.key("ret")
        await asyncio.sleep(14 * SETTLE_SCALE)
        async with budget(PANE_BUDGET, "System Settings") as step:
            await walk.wait_for_page(step, vm, "settings", lambda f: diff_from(f, "settings"), work)

        log_step("  search `remote login`")
        await press(vm, SETTINGS_SEARCH, 2)
        await vm.key("ctrl+a")
        await asyncio.sleep(1 * SETTLE_SCALE)
        await vm.key("backspace")
        await asyncio.sleep(1 * SETTLE_SCALE)
        await walk.type_into(vm, SETTINGS_SEARCH, "remote login")
        await asyncio.sleep(10 * SETTLE_SCALE)

        # = THE RESULT ROW IS AT y=335, NOT y=303. MEASURED on the local run: the first row is
        # `Sharing` and clicking it opens the Sharing pane; `Remote login` is directly beneath it.
        log_step("  open the Remote Login pane")
        await press(vm, REMOTE_LOGIN_RESULT, 5)
        async with budget(PANE_BUDGET, "the Remote Login sheet") as step:
            await walk.wait_for_page(step, vm, "remote-login",
                                     lambda f: diff_from(f, "remote-login"), work)

        # = TURN IT ON. MEASURED: the switch at (1145,353), and the sheet then asks for the account to
        # be allowed in - which is why the wait afterwards is for `log in to this computer`.
        log_step("  turn Remote Login on")
        await press(vm, REMOTE_LOGIN_SWITCH, 4)

        # = THE SHEET SAYS IT IS ON BY DRAWING THE ACCOUNT ROW, AND THAT IS COMPARED AS A PICTURE.
        #
        # No OCR: MEASURED on the frames this family produces, OCR returns an empty string on two of
        # several prompt frames and misreads short words, so it is not allowed to decide a page here.
        # `page-remote-login-on.png` is the sheet with the switch ON - the state this step exists to
        # reach - and REMOTE_LOGIN_ON_RECT is the row it draws there.
        log_step("  wait for the switch to read on")
        async with budget(PANE_BUDGET, "the Remote Login switch") as step:
            while True:
                frame = await vm.screenshot()
                if diff_from(frame, "remote-login-on") <= 0.05:
                    step.note("the sheet now lists the accounts allowed to log in")
                    break
                step.note("the switch still reads off (%.4f differs)"
                          % diff_from(frame, "remote-login-on"))
                await step.sleep(3)

        log_step("  close the pane")
        await press(vm, REMOTE_LOGIN_SHEET_CLOSE, 5)

        # = 6 - SSHD, PROVEN OVER SSH. A switch that reads on is not a daemon that answers; these are
        # the walk's own four proofs, and the first one is the one that matters.
        log_step("6 - wait for sshd")
        async with budget(SSHD_BUDGET, "sshd") as step:
            while True:
                try:
                    result = await vm.ssh("sw_vers -productVersion", ssh=creds, timeout=20)
                except Exception as e:  # noqa: BLE001 - not up YET is the expected case
                    step.note("sshd is not answering yet (%s)" % str(e)[:60])
                    await step.sleep(10)
                    continue
                if result.status == 0:
                    step.note("macOS %s" % result.output.strip())
                    break
                step.note("ssh answered %d: %r" % (result.status, result.output.strip()[:60]))
                await step.sleep(10)

        for label, command in (
                ("the account", "id -un"),
                ("disk utility", "diskutil list | head -5"),
                ("the machine's name", "scutil --get LocalHostName || true"),
                ("what is absent", "command -v brew || true"),
        ):
            log_step("  prove %s over ssh" % label)
            result = await vm.ssh(command, ssh=creds, timeout=60)
            step_lines = (result.output or "").strip().splitlines()[:4]
            log_step("    %s" % (step_lines[0] if step_lines else "(no output)"))

        # = 7 - THE ONE THING THIS DISK MUST NOT CARRY FORWARD: the hibernation image, which is the size
        # of the guest's RAM. MEASURED, two products of the same 63 steps: 15.10 GiB with this delete
        # and 27.68 GiB without it - 12.6 GiB, which is `/private/var/vm/sleepimage` to the megabyte.
        # The delete only reaches the host because `discard=unmap` is on the disk's `-drive` line.
        log_step("7 - stop macOS writing a hibernation image, and remove the one that is there")
        cleanup = (
            "printf '%s\\n' \"$PASSWORD\" | sudo -S -p '' sh -c '"
            "pmset -a hibernatemode 0 autopoweroff 0; "
            "rm -f /private/var/vm/sleepimage; "
            "rm -f /private/var/vm/swapfile*; "
            "sync; echo --- vm ---; ls -l /private/var/vm/ 2>&1 | head -4; df -h / | tail -1'")
        result = await vm.ssh(cleanup.replace("$PASSWORD", password), ssh=creds, timeout=300)
        for line in (result.output or "").strip().splitlines()[-6:]:
            log_step("    %s" % line)

        written = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        if written < 512:
            raise SystemExit(
                "the desktop is on screen but the disk allocates only %d MiB - nothing was written "
                "(the last logged step is the one to read)" % written)
        log_step("the ssh stage is over", "disk %d MiB allocated" % written)
    finally:
        await vm.stop()


if __name__ == "__main__":
    raise SystemExit("this file is a LEG: run it with easyvm-run-async, not as a script")

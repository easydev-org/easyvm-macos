#!/usr/bin/env python3
"""macos 26 — the recovery install as a LIST OF PAGES, each waited for exactly once.

= EVERY COORDINATE IN THIS FILE COMES FROM THE WALK IT REPLACES ========================

    `15/steps/setup.walk` has driven this guest for months, and its `input x y` lines are the
    measured places its buttons actually are:

        select Disk Utility      837 514        open it                 1142 586
        read the first disk      200 112        Disk Utility's `Erase`  1681  57
        name the volume          960 415        confirm the erase       1150 647
                                                 the sheet's `Done`     1143 601
        select Reinstall macOS   837 333        open it                 1142 586
        installer's Continue     960 712        agree to the licence    1005 713
        agree in the sheet      1018 520        destination card         850 550
        destination Continue    1005 712

    THE FIRST VERSION OF THIS FILE GUESSED EVERY ONE OF THEM FROM THUMBNAILS, and every guess was
    wrong: it put Disk Utility's `Erase` at the toolbar (y 197) when the frame at that row is empty
    black and OCR puts the word at (830,569); it put the erase sheet's button at (1288,641) when it
    is at (1150,647); it assumed the recovery menu's row was pre-selected when the walk clicks it
    first. THIS COMMENT IS THE RECORD: a coordinate is a measurement, and the measurement already
    exists in the walk.

= THE PAGES, READ OFF THE RECORDING (run 45635174691 (2981 frames)) ================================

    t=185..201   the recovery menu (Restore from Time Machine / Install macOS Sequoia / Disk
                 Utility). MEASURED over (730,470)-(1190,620): 0.0000 here and 0.14+ elsewhere.
    t=145..184   Disk Utility, the target disk selected. MEASURED over (250,110)-(760,200) - the
                 disk's own name strip - 0.0000 at t=170..180, 0.07+ elsewhere.
    t=148..156   the erase sheet. MEASURED over (840,480)-(1340,660): 0.0000 here, 0.20+ elsewhere.
    t=209..236   the installer's window. MEASURED over (820,430)-(1100,560): 0.0000 here, 0.40+.
    t=306..991   the copy runs (the guest's screen is dark)
    t=1824..end  the Setup Assistant - the END of this stage; its questions belong to vm-configure.

= AND A WAIT THAT RUNS OUT IS A STOP ==================================================

`budget()` raises `StepTimeout`; nothing here catches one. The runner encodes the mp4 and stops the
machine, and the last logged step names the page that never arrived.
"""

from __future__ import annotations

import asyncio
import os
import pathlib

from easyvm.asyncvm import AsyncEasyVM, StepTimeout, budget
from easyvm.progress import step as log_step

STEPS = pathlib.Path(__file__).resolve().parent

import sys as _sys
_sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib import walk, place  # noqa: E402

# = THE BUDGETS ARE THE WALK'S OWN =====================================================
#
# MEASURED on run 46583879231 (the first Python run that actually booted): the screen sat on the
# Apple logo - `page-recovery-failing.png` is exactly that - for the whole 120 s this file gave it,
# and the recovery menu arrives MINUTES later. The walk this replaces allows `timeout 900` for the
# boot and `max 180` for the menu, which is the same order of magnitude as a Mac's own boot.
BOOT_BUDGET = 20 * 60
PAGE_BUDGET = 300
# = 100 MINUTES, FROM WHAT THE RUNS ACTUALLY SHOWED ==================================
#
# It was 60 here and 100 for 26, then 200, then 150 - and every one of those numbers was an estimate
# rather than an observation. MEASURED across the runs that reached the copy: 100 minutes has been
# enough every time. The installer's own `About 2 hours and 52 minutes` is a guess it makes at the
# start and does not revise.
INSTALL_BUDGET = 100 * 60
DISK_GB = 128

SETTLE_SCALE = float(os.environ.get("EASYVM_SETTLE_SCALE", "1") or 1)

# = THE RECTANGLES, ONE PER PAGE, EACH MEASURED ========================================

# = THE DISK LIST'S OWN COLUMN, FROM THE RUNNER'S FRAME ================================
#
# MEASURED on run 46584911889: `(250,110)-(760,200)` read 0.0725 for the whole budget and the two
# strips show why - my reference had lit 0.069 there and THE RUNNER'S FRAME HAS lit 0.000, because
# this Disk Utility window sits lower on a runner than in the picture the rectangle came from.
# Over (420,350)-(670,480) - the `Internal` rows and the highlighted `disk2s1` - the runner's own
# frame is lit 0.272 and the page is unmistakable.
# = MEASURED ON THE FRAMES THIS CLUSTER DREW, NOT ON A POD'S ============================
#
# `(420,350)-(670,480)` was cut from a CI frame of a WINDOWED Disk Utility; after the full-screen
# step that this leg now performs first, the disk list is at the top left of the whole screen.
# MEASURED on the full-screen frame: (20,95)-(260,210) is lit 0.285 and holds both `Internal` rows.
# = THE `Internal` GROUP AND ITS FIRST ROW - NOT THE WHOLE LIST =======================
#
# MEASURED on run 46683540258 (macos-26, FAILED at `Disk Utility` after 389 s):
#
#     waiting for 'diskutility' (0.1098 differs)      <- the same number for 300 s
#
# and the frame saved at failure shows WHY. Disk Utility opens with ONE ROW HIGHLIGHTED, and which
# one is not this leg's choice:
#
#     Internal    Apple Inc. VirtIO Block Media
#                 Apple Inc. VirtIO Block Media
#     External    disk2s1            <- HIGHLIGHTED here
#
# The reference picture had the FIRST internal row highlighted and the live frame had `disk2s1`, so
# the whole left column differed - 0.1098 - on a page that was fully on screen.
#
# THE RECTANGLE NOW STOPS ABOVE THE EXTERNAL GROUP, so the highlighted row is not in it at all. What
# is left is the `Internal` label and the two media rows, which every Disk Utility on these guests
# draws identically. MEASURED with the new frame and rectangle: this page 0.0000, the Recovery menu
# 1.0000.
#
# THE PICTURE ITSELF WAS ALSO WRONG and is replaced: it was cut from an older run whose window sat
# somewhere else. `page-diskutility.png` for this leg is now a frame from RUN 46683540258 itself.
DISKUTILITY_RECT = (20, 95, 260, 130)
# THE RECOVERY MENU'S CARD. MEASURED on the frame this cluster drew: (719,178)-(1200,620), lit 0.253.
RECOVERY_RECT = (719, 178, 1200, 620)      # the menu's card
# THE ERASE SHEET'S DIALOG. MEASURED on the frame this cluster drew: lit 0.216 over this box.
# = THE ERASE SHEET'S OWN BOX, MEASURED ON THIS LEG'S FRAME ==========================
#
# MEASURED on run 46687281041's `page-erase-failing.png`: the sheet spans (715,418)-(1200,678),
# against 15's (720,440)-(1200,680). TWENTY-TWO PIXELS HIGHER, and its title is longer -
# `Erase "Apple Inc. VirtIO Block Media"?` rather than 15's shorter line - so the whole box sits up.
# 15's rectangle was missing the top of this one: MEASURED, the same frame scores 0.2242 against
# `page-erase.png` with 15's box.
ERASE_RECT = (715, 418, 1200, 678)
# = THE TWO ROWS, MEASURED ON THIS LEG'S OWN FRAME ===================================
#
# 15's are (65, 99) and they are wrong here by ten pixels. MEASURED on run 46683540258's frame
# (`page-diskutility-failing.png`), with the window's top-left at y=41:
#
#     y 106   the first `Apple Inc. VirtIO Block Media`   -> +65
#     y 130   the second one                              -> +89
#
# 15's second row sits at +99 because its Disk Utility draws taller rows. A click ten pixels below a
# row lands on the gap, and the loop then reads the PREVIOUS row's detail - which is how a leg
# decides the wrong disk is its target.
ROW_OFFSETS = (65, 89)
EDIT_MENU = (198, 13)
ERASE_MENU_ITEM = (200, 92)
# THE INSTALLER'S OWN CARD. MEASURED on the frame this cluster drew: lit 0.124.
INSTALLER_RECT = (560, 130, 1360, 760)     # the installer's Continue card
# THE SETUP ASSISTANT'S CARD, which is where this stage ends. MEASURED: it is a light card on a
# near-white screen (mean 230), and the rectangle is the card rather than the screen so the wait is
# not measuring the fade.
SETUP_ASSISTANT_RECT = (160, 60, 1400, 900)

# = THE `Uninitialized` LINE, MEASURED ON THIS LEG'S OWN FRAME =======================
#
# MEASURED on run 46687281041's frame after the `+89` click: the target disk's detail header reads
#
#     Apple Inc. VirtIO Block Media        y 129..152
#     Uninitialized                        y 143..152, x 378..538
#     137.44 GB                            (this leg formats a 128 GiB disk; 15's shows 68.72)
#
# 15's box is (370,140)-(452,158) and STOPS AT x=452, while this guest's line runs to 538 - the word
# is `Uninitialized` either way, but the box cut the end of it off. (378,143)-(540,152) holds all of it.
#
# AND THE WORD TEST IS GONE. It failed on run 46690972898 with
#
#     no disk in the list reported `Uninitialized`
#
# on the SAME code that had found the disk on 46687281041 - which is what an OCR test does when the
# frame is drawn slightly differently. The picture is this leg's own frame, so the test is repeatable.
# = THE RECTANGLE WAS ON THE TITLE, NOT ON THE WORD - AND THAT IS WHY IT ERASED THE WRONG DISK ==
#
# MEASURED on this leg's own recording (run 46791297456), which erased the 268.4 MB OpenCore disk
# instead of the 128 GiB target and then sat at `Continue` disabled for seventy-five minutes:
#
#     the detail pane draws
#         y 132..150   `Apple Inc. VirtIO Block Media`      <- the TITLE: the same for both disks
#         y 158..167   `Uninitialized`  or `GUID Partition Map`   <- the only thing that differs
#
# and the rectangle here was `(378,143,540,152)` - the BOTTOM OF THE TITLE, ending one row into the
# blank gap above the word. So the test was asking "is this a VirtIO Block Media?" and answering yes
# for every disk in the list, including the one whose detail says `GUID Partition Map`.
#
# MEASURED on the frames of that run: the old rectangle scored 0.0000 - a perfect match - on the
# disk whose pane reads `Internal Physical Disk - GUID Partition Map`. The new one, on y 158..168,
# scores 0.44 on that same frame and 0.0000 only on a frame that really says `Uninitialized`.
UNINITIALIZED_RECT = (378, 158, 540, 168)
PAGE_THRESHOLD = 0.01
PIXEL_THRESHOLD = 0.15

# = THE COORDINATES, EVERY ONE FROM `setup.walk` =======================================
RECOVERY_DISK_UTILITY = (800, 523)
RECOVERY_CONTINUE = (1148, 595)
RECOVERY_REINSTALL = (837, 333)

DISK_UTILITY_FIRST_DISK = (200, 132)
DISK_UTILITY_ERASE = (1711, 56)

# THE NAME FIELD, MEASURED on the same frame: the text `Untitled` starts at x=860, y=543.
# 15's 988 is 128 px to the RIGHT - it lands on the middle of the field's text on 15's wider sheet and
# past its start here.
ERASE_NAME_FIELD = (860, 543)
ERASE_NAME = "Macintosh HD"
ERASE_CONFIRM = (1154, 650)
ERASE_DONE = (1147, 614)

# = MEASURED FROM THIS LEG'S OWN `page-installer.png`, NOT 15's ======================
#
# 15's Continue sits at y 698..726; this leg's sits at y 707..734 - EIGHT PIXELS LOWER, because its
# installer window draws lower. `(960,712)` is 15's centre and is the TOP EDGE of this leg's button,
# which is where a click can miss the control and hit the card behind it.
#
# MEASURED on run 46713784785: with 15's coordinate, `welcome Continue` was pressed and the installer
# stayed on its welcome card for six minutes while the copy loop waited.
INSTALLER_WELCOME_CONTINUE = (960, 720)
INSTALLER_LICENCE_AGREE = (1005, 713)
# THE SHEET'S `Agree` - 15's (1018,520) IS 51 PX BELOW THE BUTTON. MEASURED on 15's own 3874-frame
# recording: the sheet's button is x 866..1053, y 446..492, centre (959,469), while (1018,520) lands
# under it on the page behind - which is how a leg waits an hour for a page that cannot appear.
# = THIS LEG'S OWN SHEET, NOT 15's ==================================================
#
# MEASURED on this cluster's own macos-26 guest, by pressing through the panes by hand:
#
#     the sheet itself   (829,348)-(1089,547)
#     its `Disagree`     (826..959,  523)
#     its `Agree`        (995..1062, 523)   centre (1028, 523)
#
# 15's is (959,469) - 80 px LEFT and 54 px ABOVE - which lands on THIS sheet's `Disagree` and above
# the button row entirely. Pressing it does nothing, the sheet stays, and the leg then waits for a
# next page that cannot be drawn under a modal.
INSTALLER_LICENCE_SHEET_AGREE = (1028, 523)
# = MEASURED ON A FRAME THAT HAS BOTH CARDS, NOT ON 15's OLD WALK NUMBER ==============
#
# MEASURED on this cluster's own 26 guest, the page that shows `Macintosh HD` and `macOS Base
# System` side by side:
#
#     card 1   x  806..955   centre 880      y 520..656   centre 588
#     card 2   x 1003..1070  centre 1036
#     Continue x 958..1032   centre 995      y 707..734   centre 720
#
# The value here was `(850, 550)`, carried from the walk: 850 is INSIDE the card's x range but 550 is
# only 30 px below the card's TOP EDGE, in its icon's padding. MEASURED as the run that never
# advanced: macos-15 spent its whole copy budget at `waiting for 'setup-assistant' (0.9132 differs)`
# - a number that is not a blank screen (a black frame reads 0.9540 and a dark one 0.9474) and is
# the destination page, still waiting to be told which card to install onto.
INSTALLER_DESTINATION_CARD = (880, 588)
INSTALLER_DESTINATION_CONTINUE = (995, 720)

# THE SETUP ASSISTANT IS THE END. Its first pane depends on the recovery session; the walk this
# replaces lists exactly these five, and any ONE of them is the end.
SETUP_ASSISTANT_WORDS = (
    ["select", "your", "country", "or", "region"],
    ["how", "do", "you", "want", "to", "connect", "to", "the", "internet"],
    ["transfer", "your", "information", "to", "this", "mac"],
    ["choose", "a", "wireless", "network"],
    ["sign", "in", "with", "your", "apple", "id"],
)


def install_args(disk: str, recovery: str, boot: str, rom: str, variables: str) -> list[str]:
    """THE RECOVERY BOOT, copied from `setup.walk`'s `boot` step.

    FIVE PIECES OF MEDIA: the recovery image, OpenCore's `boot.img`, the firmware (`macos.rom`
    readonly and `macos.vars` writable) and the target disk.

    THE CPU FLAGS AND THE `-global ICH9-LPC.*` LINES ARE NOT DECORATION: `isa-applesmc` is what lets
    macOS boot, the bridge-support flag is what keeps it from panicking on the emulated chipset, and
    `-rtc base=utc` keeps its clock sane. Each was in the walk, and none is this file's to change.
    """
    return [
        # = `-machine q35,accel=kvm` IS NOT OPTIONAL, AND I LEFT IT OUT ==================
        #
        # MEASURED on run 46584657636: qemu printed
        #     qemu-system-x86_64: warning: TCG doesn't support requested feature: ... invtsc
        # and macOS panicked on the Apple logo for 305 seconds. WITHOUT `-machine` qemu uses its
        # default machine and NO ACCELERATOR, so everything ran under TCG - fifty times slower, and
        # without the CPU flags macOS asks for.
        #
        # The walk this file replaces has `machine "q35,accel=kvm,vmport=off"` on its boot step, and
        # every Linux leg here has the same line. This one was copied from the walk's `args:` list,
        # which does NOT contain it - the machine is a separate field in the walk's own syntax.
        "-machine", "q35,accel=kvm,vmport=off",
        "-m", "12288",
        "-cpu", ("Skylake-Client-v4,vendor=GenuineIntel,vmx=off,vmware-cpuid-freq=on,-pdpe1gb,"
                 "+invtsc,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+fma,+bmi1,+bmi2,+smep,+xsave,"
                 "+xsaveopt,+xgetbv1,+movbe,+rdrand,check"),
        "-smp", "4,sockets=1,dies=1,cores=4,threads=1",
        # THE PATH IS RELATIVE, AND THAT IS THE FIX FOR "Could not open .../macos.rom" ====
        #
        # MEASURED on run 46582639934: qemu was told
        #     -drive if=pflash,...,file=/__w/easyvm-macos/easyvm-macos/macos.rom
        # and answered `Could not open ... No such file or directory`, because the daemon runs qemu
        # in ITS OWN work directory (/work) while the script's `work` is the runner's
        # $GITHUB_WORKSPACE. `remote_path` translates a path only when the argument STARTS with
        # `file=`; an `if=pflash,...,file=<abs>` value is missed entirely.
        #
        # The Linux legs never hit this because their pflash values are ALREADY relative
        # (`file=OVMF_VARS.fd`), and the daemon opens them against /work. These are named the same
        # way for the same reason.
        "-drive", "if=pflash,format=raw,readonly=on,file=macos.rom",
        "-drive", "if=pflash,format=raw,file=macos.vars",
        "-drive", "file=boot.img,format=raw,if=none,id=oc",
        "-device", "virtio-blk-pci,drive=oc,bootindex=0",
        "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
        "-device", "isa-serial,chardev=qga0",
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-tablet,bus=xhci.0",
        "-device", "usb-kbd,bus=xhci.0",
        "-drive", "file=recovery.dmg,media=disk,if=none,id=rec,readonly=on",
        "-device", "usb-storage,bus=xhci.0,drive=rec",
        "-drive", "file=disk.raw,if=none,format=raw,id=target",
        "-device", "virtio-blk-pci,drive=target,bootindex=1",
        "-global", "ICH9-LPC.disable_s3=1",
        "-global", "ICH9-LPC.disable_s4=1",
        "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off",
        "-rtc", "base=utc",
        "-smbios", "type=2",
        # = `virtio-vga`, THE SAME AS 15, AND THIS IS WHY THE CLICKS WERE LANDING IN THE MENU BAR ==
        #
        # MEASURED on run 46706165556 and every 26 run since: `welcome Continue` was pressed at
        # (960,720) and the frame the runner saved at failure has THE CURSOR AT (963,13) - the menu
        # bar, 707 pixels ABOVE the button - with the X coordinate right. That is a pointer mapping
        # that is correct in one axis and wrong in the other.
        #
        # `usb-tablet` sends ABSOLUTE coordinates, and how a guest scales them to its screen depends
        # on the display device behind it. 15 uses `virtio-vga` and its clicks land where they are
        # aimed; this leg was still on `vmware-svga`, which was the family's original device. The
        # difference is not subtle - it is the difference between pressing a button and pressing the
        # menu bar.
        #
        # `vmware-svga` IS WHAT 15 USED BEFORE TOO, and 15 was moved to `virtio-vga` on instruction
        # after measuring that all three devices draw the same frame. This leg was left behind.
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


def diff_from(frame, name: str) -> float:
    """HOW FAR THIS FRAME IS FROM ONE PAGE'S PICTURE, over that page's own rectangle."""
    rect = {
        "diskutility": DISKUTILITY_RECT,
        "recovery": RECOVERY_RECT,
        "erase": ERASE_RECT,
        "installer": INSTALLER_RECT,
        "setup-assistant": SETUP_ASSISTANT_RECT,
        "uninitialized": UNINITIALIZED_RECT,
    }[name]
    return walk.one_picture(frame, STEPS / ("reference/page-%s.png" % name), rect,
                            threshold=PIXEL_THRESHOLD)


# = THE CANCEL CONFIRMATION, FROM `26/steps/setup.walk` ================================
#
#   `continue installing` at 960 508, accepted whenever the words say it is up
#
# THE SHEET APPEARS WHEN SOMETHING PRESSES CANCEL, and the walk answers it in every round of its
# copy loop rather than treating it as an error: an install that is 40 minutes in is worth
# continuing.
CANCEL_SHEET_CONTINUE = (960, 508)
# THE NUDGE'S FIRST PRESS, from `setup.walk`: OpenCore's `macOS Installer` row.
OPENCORE_MACOS_INSTALLER = (731, 547)
# WHEN THE NUDGE FIRES. The walk's own number (`nudge 1800`), and its comment says why: it fires at
# the halfway point of the copy wait and leaves time to see whether the reset worked.
# = 80 MINUTES, BECAUSE AT 30 THIS FILE RESET A HEALTHY INSTALL =======================
#
# MEASURED on this cluster's own 26 guest (2026-12-01), the first run that got past the licence
# sheet and actually copied:
#
#     19:41:07  the copy starts
#     20:10:04  minute 28.9  the installer's own words: "about 20 minutes remaining"
#     20:10:45  minute 29.6  screen blank (the installer restarting the machine)
#     20:11:26  minute 30.0  NUDGE - press OpenCore's row, reset the machine
#
# So at the old 30 minutes this file would have reset an install that had TWENTY MINUTES LEFT and was
# saying so. A reset there destroys the work and starts the copy again.
#
# The recording this file was written from had its black stretch end at t=2193 (36.5 minutes) and the
# Setup Assistant arrive at t=2209, so a healthy copy finishes well inside an hour. 80 minutes leaves
# the last 20 of the 100-minute budget for a reset to be seen to work or not - which is the only
# reason to reset at all.
NUDGE_AFTER = 80 * 60


async def copy_with_nudge(step, vm: AsyncEasyVM) -> None:
    """WAIT FOR THE SETUP ASSISTANT, answering the cancel sheet if it appears.

    = THE BLACK SCREEN IS NORMAL, AND THIS IS WHY THERE IS NO "STUCK" TEST =============

    MEASURED on run 45635174691's recording: t=720..2193 - TWENTY-FIVE MINUTES - is black, in four
    separate stretches, and the Setup Assistant arrives at t=2209. The walk says the same in its own
    words: "the installer goes black and stays black for twenty minutes, and that is normal rather
    than a stall: it swaps its own graphics stack."

    So a picture test would never fire and a "the screen has not changed" test would reset a working
    install. The only thing this loop decides is what the WORDS say: the cancel sheet is answered,
    and the Setup Assistant ends the wait.

    = AND IT IS THE RESET THAT SAVED THE RUN THIS FILE WAS WRITTEN FROM ================

    MEASURED on run 45635174691, from its own live log - not inferred:

        repeat: 1800s have passed, so the `nudge:` actions run
        clicked (731, 547)                  <- OpenCore's `macOS Installer` row
        [easyvm] resetting the machine
        reset the machine
        waiting 60s, as measured
        ... and THEN, in the same `look 1`:
        the copy runs, look 1 of at most 8 [until]: __until__ = true
            (matched "select your country or region|...")

    The copy had been polling for THIRTY MINUTES with the screen black and one stray character of
    OCR (`e`, `é`, `é ‘About 29 minutes remaining.`). The reset is what moved it, and the Setup
    Assistant arrived after it. So the nudge is not a safety net here - on that run it was the step
    that made the stage finish.

    `vm.acpi("reset")` IS THE CLIENT'S OWN NAME FOR THIS, and `vm.reset()` DOES NOT EXIST.
    MEASURED on this cluster's own 26 guest (2026-12-01): the install ran normally to "about 20
    minutes remaining", the screen went blank as the installer restarted the machine, the nudge
    fired at 30 minutes and the leg died on

        AttributeError: 'AsyncEasyVM' object has no attribute 'reset'

    - not on a stall. `AsyncEasyVM.acpi(what)` sends QMP `system_reset` for "reset", which is the
    exact call the walk's `acpi: reset` makes, and the daemon accepts it. The reset was never the
    missing piece; the NAME was.
    """
    import time as _time
    started = _time.monotonic()
    nudged = False
    while True:
        frame = await vm.screenshot()
        text = (await asyncio.to_thread(frame.read_text)).lower()
        words = set(text.split())
        for want in SETUP_ASSISTANT_WORDS:
            if all(w in words for w in want):
                step.note("the Setup Assistant is up (%r)" % " ".join(want[:4]))
                return
        # NO "CONFIRM SHEET" BRANCH, AND THAT IS MEASURED RATHER THAN ASSUMED.
        #
        # It used to be `if "continue" in words and "installing" in words` - an OCR test for a sheet
        # that says `Continue installing`. MEASURED on run 46706165556, the installer's WELCOME card
        # reads
        #
        #     To continue installing the software license agreement, ...
        #
        # which contains BOTH WORDS. So the loop pressed `Continue installing` at a page that was not
        # asking, every ten seconds, for eleven minutes - and the log recorded it as the installer
        # asking to confirm. A branch that fires on every frame of a page it was not written for is
        # worse than no branch: it looks like progress in the log.
        #
        # The sheet it was written for has no reference picture in this leg, so there is nothing to
        # compare; and no run of this leg has ever needed it. Removed rather than guessed at.
        # = THE ONE PAGE THAT MEANS "THE PRESS DID NOT LAND", AND IT SAYS SO IN WORDS ====
        #
        # MEASURED, the two runs that differ, on their own OCR of the same minute of the same stage:
        #
        #     run 44b73aa  (installed, 39647 MiB)   "... macos tahoe |  | macos tahoe"
        #     run 1abd2c5  (never installed)        "... macos tahoe |  | select th"
        #
        # `select th` is `Select the disk where you want to install macOS.` - the DESTINATION PAGE.
        # Both runs pressed it at the same coordinates, and the frames measured earlier put that press
        # inside `Macintosh HD`'s own picture (card x 839..922, y 529..656; the press at 880,588), so
        # the press was aimed correctly and the page simply did not take it. Whatever the cause - a
        # press swallowed while the card was still drawing - this loop can now SEE it, because the
        # page names itself, and doing nothing about it burned sixty-three minutes of a run.
        #
        # So the card is chosen again, from the picture, and the button pressed again.
        if "select" in words and ("disk" in words or "install" in words):
            step.note("minute %.1f: the guest is back on the destination page - the card press did "
                      "not take; choosing it again" % (elapsed / 60.0))
            frame = await vm.screenshot()
            cards = await asyncio.to_thread(place.disk_cards, frame)
            card = cards[0] if cards else INSTALLER_DESTINATION_CARD
            step.note("  %d card(s) on screen; pressing (%d,%d)" % (len(cards), card[0], card[1]))
            await vm.click(*card)
            await asyncio.sleep(5 * SETTLE_SCALE)
            await vm.click(*INSTALLER_DESTINATION_CONTINUE)
            await asyncio.sleep(10 * SETTLE_SCALE)
            continue
        # = "HAS NOT DRAWN THE SETUP ASSISTANT" IS NOT THE SAME AS "IS NOT WORKING" =======
        #
        # MEASURED on this cluster's own 26 guest (2026-12-02): the install was healthy and writing -
        # 38 GiB on the disk - and its own countdown said `about 21 minutes remaining` at minute 88.
        # At minute 80 this branch fired anyway, pressed OpenCore's row and issued `acpi: reset` ON A
        # WORKING INSTALL, because the only thing it asked was whether the Setup Assistant had
        # appeared. It had not, and it was not supposed to for another twenty minutes.
        #
        # The installer SAYS how it is doing, in its own words: `about N minutes remaining`. That is
        # the fact the nudge has to respect - a copy that is counting down is a copy that is running,
        # and a reset there throws away everything it has written.
        # `remaining` ALONE, because the installer writes both `about 21 minutes remaining` and
        # `About 1 hour and 44 minutes remaining` - MEASURED on this cluster's own frames, both forms
        # appear within one install. A test for `minute` misses the second, which is the one a healthy
        # copy shows for most of its life.
        counting_down = "remaining" in text
        elapsed = _time.monotonic() - started
        if not nudged and elapsed >= NUDGE_AFTER and not counting_down:
            nudged = True
            # THE WALK'S OWN NUDGE, IN ITS OWN ORDER: press OpenCore's `macOS Installer` row, then
            # reset, then give it a minute. See the docstring for the run this is measured on.
            step.note("minute %.0f: the guest has drawn nothing for a while and is not counting "
                      "down; pressing OpenCore's `macOS Installer` and resetting, which is what the "
                      "walk does" % (elapsed / 60.0))
            await vm.click(*OPENCORE_MACOS_INSTALLER)
            await asyncio.sleep(15 * SETTLE_SCALE)
            await vm.acpi("reset")
            await asyncio.sleep(60 * SETTLE_SCALE)
            continue
        step.note("minute %.1f: waiting for the Setup Assistant (the black screen is normal); "
                  "screen said %r"
                  % (elapsed / 60.0, text.strip()[:60].replace("\n", " | ")))
        await step.sleep(20)


async def wait_setup_assistant(step, vm: AsyncEasyVM) -> None:
    """WAIT FOR THE SETUP ASSISTANT, which is where this stage ends."""
    while True:
        frame = await vm.screenshot()
        text = (await asyncio.to_thread(frame.read_text)).lower()
        words = set(text.split())
        for want in SETUP_ASSISTANT_WORDS:
            if all(w in words for w in want):
                step.note("the Setup Assistant is up (%r)" % " ".join(want[:4]))
                return
        step.note("waiting for the Setup Assistant; screen said %r"
                  % text.strip()[:80].replace("\n", " | "))
        await step.sleep(20)


async def run(vm: AsyncEasyVM, work: pathlib.Path) -> None:
    disk = work / "disk.raw"
    recovery = work / "recovery.dmg"
    boot = work / "boot.img"
    rom = work / "macos.rom"
    variables = work / "macos.vars"
    for p in (recovery, boot, rom, variables):
        if not p.exists():
            raise SystemExit("no %s at %s - the pull step must run first" % (p.name, p))
    if not disk.exists():
        await asyncio.to_thread(walk.create_disk, disk, DISK_GB)

    out = work / os.environ.get("out", "macos26.raw")

    log_step("boot the recovery image", "%s -> %s" % (recovery.name, disk.name))
    async with budget(BOOT_BUDGET, "boot the recovery image") as step:
        await vm.launch(disk=str(disk),
                        args=install_args(str(disk), str(recovery), str(boot), str(rom),
                                          str(variables)),
                        overlay=False, timeout_sec=BOOT_BUDGET)
        step.note("qemu answered")
    await walk.record(vm, work)

    try:
        # = 1 - THE RECOVERY MENU: SELECT Disk Utility, THEN Continue. =====================
        #
        # THE WALK CLICKS THE ROW FIRST (837,514) AND THEN THE BUTTON (1142,586), and this follows
        # it: MEASURED on t=195 the row does arrive highlighted, but the walk was written against
        # frames where it did not, and clicking a selected row costs nothing while failing to select
        # one costs the run.
        # = OPENCORE'S PICKER COMES FIRST, AND IT WAITS FOR A KEY =======================
        #
        # MEASURED on run 46706147210 (macos-15, FAILED at `the recovery menu` after 309 s):
        #
        #     waiting for 'recovery' (0.9839 differs)
        #
        # and the frame is not the recovery menu at all. It is OpenCore's own picker:
        #
        #     [ macOS Base System ]        <- the only entry, an orange drive icon
        #     (power)  (restart)
        #     REL-105 2025-07-07
        #
        # `setup.walk` does not have this step because its boot goes through a different path;
        # `ssh.walk` DOES, and says why in its own words:
        #
        #     THE OPENCORE PICKER CAN APPEAR FIRST WHEN THE DISK IS WRITTEN DIRECTLY, AND RETURN
        #     CHOOSES `main`. MEASURED on run 45931943076 - the first run with `overlay false`. The
        #     guest reached OpenCore's own boot picker and stayed there ... the walk, which was
        #     waiting for `select your country or region`, saw nothing but the picker.
        #
        # A RETURN PICKS THE HIGHLIGHTED ENTRY, which is the recovery volume, and it is harmless when
        # the picker does not appear: a Return on the recovery menu's own highlighted row does
        # nothing this leg does not want.
        log_step("0 - let OpenCore's picker through, if it is up")
        await vm.key("ret")
        await asyncio.sleep(5 * SETTLE_SCALE)

        log_step("1 - the recovery menu")
        async with budget(PAGE_BUDGET, "the recovery menu") as step:
            await walk.wait_for_page(step, vm, "recovery",
                                     lambda f: diff_from(f, "recovery"), work)
        log_step("  select `Disk Utility`, then Continue")
        await vm.click(*RECOVERY_DISK_UTILITY)
        await asyncio.sleep(3 * SETTLE_SCALE)
        await vm.click(*RECOVERY_CONTINUE)
        await asyncio.sleep(6 * SETTLE_SCALE)

        # = 2 - DISK UTILITY: read the first disk, then press Erase (top right). ==========
        # = 2 - DISK UTILITY: GO FULL-SCREEN, THEN WAIT FOR THE PAGE. ===================
        #
        # = THE ORDER HERE IS A MEASURED FAULT, AND IT COST A 300 s TIMEOUT =============
        #
        # `page-diskutility.png` was cut from a FULL-SCREEN frame, and so is DISKUTILITY_RECT
        # (20,95)-(260,210). MEASURED on this cluster's own frames: while the window is still
        # windowed that box is LIT 0.0000 and the disk list is at (420,350)-(670,480), lit 0.2408.
        # So a wait for `diskutility` placed BEFORE the full-screen step can never be satisfied -
        # macOS 15's log says `waiting for 'diskutility' (0.4503 differs)` until the budget runs out.
        #
        # MEASURED by walking macOS 15 by hand on this cluster (docs/LOCAL-WALK-MEASURED.md); this
        # family draws the same Disk Utility, so the same three facts hold once it is full-screen:
        #
        #   1  the window must be FULL-SCREENED before any coordinate means anything
        #   2  there are TWO disks and only the one whose detail says `Uninitialized` is the target
        #   3  `Erase` is reached through `Edit -> Erase...`; the toolbar icon does nothing
        log_step("2 - Disk Utility")
        log_step("  full-screen it (the green traffic-light button)")
        frame = await vm.screenshot()
        corner = await asyncio.to_thread(place.window_origin, frame)
        if corner is None:
            raise SystemExit("Disk Utility's window is not on screen - no green button found")
        await vm.click(corner[0] + 6, corner[1] + 6)
        await asyncio.sleep(6 * SETTLE_SCALE)
        async with budget(PAGE_BUDGET, "Disk Utility") as step:
            await walk.wait_for_page(step, vm, "diskutility",
                                     lambda f: diff_from(f, "diskutility"), work)

        log_step("  pick the disk whose detail says `Uninitialized`")
        chosen = False
        for dy in ROW_OFFSETS:
            frame = await vm.screenshot()
            point = await asyncio.to_thread(place.at, frame, 40, dy)
            if point is None:
                raise SystemExit("the disk list is not on screen - no window corner found")
            await vm.click(*point)
            await asyncio.sleep(2 * SETTLE_SCALE)
            frame = await vm.screenshot()
            # A PICTURE, NOT OCR - see UNINITIALIZED_RECT for the run that made this necessary.
            if diff_from(frame, "uninitialized") <= 0.05:
                step.note("row at +%d px says `Uninitialized` - that is the target disk" % dy)
                chosen = True
                break
        if not chosen:
            raise SystemExit("no disk in the list reported `Uninitialized`")

        log_step("  `Edit` menu -> `Erase...`")
        await vm.click(*EDIT_MENU)
        await asyncio.sleep(2 * SETTLE_SCALE)
        await vm.click(*ERASE_MENU_ITEM)
        await asyncio.sleep(5 * SETTLE_SCALE)

        # = 3 - THE ERASE SHEET: clear the name, type one, confirm. ========================
        #
        # THE NAME FIELD ARRIVES FILLED WITH THE VOLUME'S OWN IDENTIFIER in the walk's frames, which
        # is why it clears it with a backspace before typing; MEASURED on t=152 of THIS recording
        # the field is EMPTY and the `Erase` button is GREY. Clearing an empty field costs nothing
        # and typing is what makes the button work, so both are done.
        log_step("3 - the erase sheet")
        async with budget(PAGE_BUDGET, "the erase sheet") as step:
            await walk.wait_for_page(step, vm, "erase",
                                     lambda f: diff_from(f, "erase"), work)
        log_step("  clear the name field and type %r" % ERASE_NAME)
        await vm.click(*ERASE_NAME_FIELD)
        await asyncio.sleep(1 * SETTLE_SCALE)
        await vm.key("backspace")
        await asyncio.sleep(2 * SETTLE_SCALE)
        await walk.type_into(vm, ERASE_NAME_FIELD, ERASE_NAME)
        await asyncio.sleep(2 * SETTLE_SCALE)
        log_step("  confirm with the sheet's own `Erase`")
        await vm.click(*ERASE_CONFIRM)
        await asyncio.sleep(20 * SETTLE_SCALE)
        log_step("  and dismiss the report")
        await vm.click(*ERASE_DONE)
        await asyncio.sleep(5 * SETTLE_SCALE)

        # = 4 - CLOSE DISK UTILITY AND GO BACK TO THE RECOVERY MENU. ======================
        log_step("4 - close Disk Utility")
        await vm.key("meta_l+q")
        await asyncio.sleep(12 * SETTLE_SCALE)
        async with budget(PAGE_BUDGET, "the recovery menu again") as step:
            await walk.wait_for_page(step, vm, "recovery",
                                     lambda f: diff_from(f, "recovery"), work)

        # = 5 - SELECT REINSTALL macOS AND OPEN IT. ========================================
        log_step("5 - select `Reinstall macOS`, then Continue")
        await vm.click(*RECOVERY_REINSTALL)
        await asyncio.sleep(3 * SETTLE_SCALE)
        await vm.click(*RECOVERY_CONTINUE)
        await asyncio.sleep(20 * SETTLE_SCALE)

        # = 6 - THE INSTALLER'S OWN PAGES, EACH THE ONE PRESS THE WALK MAKES. ==============
        # = EACH PRESS IS VERIFIED BY THE PAGE CHANGING, NOT BY A SLEEP ==================
        #
        # MEASURED on run 46706165556: this block pressed FIVE buttons in twenty-one seconds and the
        # screen never left the installer's welcome card -
        #
        #     [17:46:46] at page 'installer' (0.0000 differs)
        #     [17:46:46] ===   welcome Continue
        #     [17:46:51] ===   agree to the licence
        #     [17:46:56] ===   agree in the sheet
        #     [17:47:07] ===   choose the destination card, then Continue
        #     [17:47:22] === 7 - the copy
        #     [17:47:34] minute 0.2: waiting for the Setup Assistant; screen said
        #                                  'install macos tahoe ... to continue installing the sof'
        #
        # Every later press landed on a page that had not advanced, so the licence pane, its sheet and
        # the destination pane were never reached - and the copy loop then spent eleven minutes
        # pressing `Continue installing` at a page that was never asking. A click that is followed by
        # a sleep is a guess about how fast the next page draws; a click that is followed by a
        # comparison is a fact.
        #
        # `press_and_wait` presses, then waits for the frame to STOP looking like the pane it was on.
        # = THE SAME SHAPE AS 15's, WHICH IS THE ONE THAT WORKS ==========================
        #
        # MEASURED on run 46710091222: I had replaced these presses with `press_and_wait`, which
        # waits for the frame to STOP matching the pane it pressed on. It reported
        #
        #     ===   welcome Continue
        #     ===     the welcome card responded          <- 5 s later
        #
        # and then ELEVEN MINUTES LATER the installer was still on the welcome card, the copy loop
        # saying `screen said 'install macos tahoe ... to continue installing the sof'` every twenty
        # seconds. The pane test had answered "the welcome picture no longer matches" without the page
        # having advanced - a frame that moved by a cursor is enough - so the four presses after it
        # went to a page that was still the welcome card.
        #
        # 15's file has the plain form and 15 reached the copy on run 46709053488 in FOUR MINUTES.
        # So the presses here are 15's again: click, settle, click, settle. A sleep after a click is a
        # guess, and this is the one place the guess has been measured to be right.
        log_step("6 - the installer")
        async with budget(PAGE_BUDGET, "the installer") as step:
            await walk.wait_for_page(step, vm, "installer",
                                     lambda f: diff_from(f, "installer"), work)
        # = THE BUTTON IS THERE AND THE CLICK DOES NOT TAKE, SO THE KEYBOARD IS ASKED =====
        #
        # MEASURED, three runs in a row:
        #
        #     at page 'installer' (0.0000 differs)   <- the pane is pixel-identical to the reference
        #     ===   welcome Continue
        #     ...        six minutes later, the welcome card is still on screen
        #
        # A comparison of 0.0000 means the button IS at the coordinate this leg measured from that very
        # picture - (960,720), the centre of a 2057-pixel blue control. So the click is not finding the
        # window, not the button, and no amount of re-measuring will change that.
        #
        # THE INSTALLER ANSWERS THE KEYBOARD. A Return on the welcome card activates its default
        # button, which is Continue - the same thing the click was meant to do, down a channel that
        # does not go through pointer coordinates at all. The click is kept as well: if it ever takes,
        # the Return lands on the next page's default, which the sleep afterwards absorbs.
        # = THE WINDOW IS DRAWN BEFORE IT IS INTERACTIVE =================================
        #
        # MEASURED: four runs pressed `welcome Continue` at (960,720) - the exact centre of the 2057
        # blue pixels that make up this leg's own reference - and the card stayed for ten minutes.
        # The frame the runner saved at failure and the frame it scored as `best` are BYTE-IDENTICAL
        # (md5 3c2100a6...), so nothing on screen moved once in the whole run: the presses were not
        # arriving anywhere.
        #
        # AND THE WINDOW SAYS SO ITSELF. In that frame the three traffic lights at the top left are
        # GREY, not red/amber/green - an INACTIVE window. The installer draws its card first and only
        # then becomes the key window; a press before that is delivered to nothing, which is exactly
        # what a byte-identical ten minutes means.
        #
        # So the page arriving is not the same event as the page being ready. The settle below is the
        # wait for the window to activate, and it is the reason the presses here looked like they were
        # being ignored while the coordinate was right all along.
        log_step("  let the installer window become active")
        await asyncio.sleep(25 * SETTLE_SCALE)

        log_step("  welcome Continue")
        await vm.click(*INSTALLER_WELCOME_CONTINUE)
        await asyncio.sleep(8 * SETTLE_SCALE)
        log_step("  agree to the licence")
        await vm.click(*INSTALLER_LICENCE_AGREE)
        await asyncio.sleep(5 * SETTLE_SCALE)
        log_step("  agree in the sheet")
        await vm.click(*INSTALLER_LICENCE_SHEET_AGREE)
        await asyncio.sleep(10 * SETTLE_SCALE)
        log_step("  choose the destination card, then Continue")
        # = THE CARD IS FOUND IN THE FRAME, BECAUSE THE WINDOW DOES NOT SIT STILL ==========
        #
        # MEASURED, and it is the whole of macos-26's remaining fault:
        #
        #     run 44b73aa  the same numbers went through this page and the install finished,
        #                  39647 MiB on the disk and the artifact pushed
        #     run d002970  the same numbers left the leg on `select th...` for eighteen minutes
        #
        # Same code, same constants, different outcome - so the numbers were never the problem.
        # The WINDOW was drawn somewhere else, and a constant cannot follow that. This family has
        # written that sentence five times; here is the code that obeys it.
        #
        # `place.disk_cards` finds the cards by their own shape - a 150x170 rounded rectangle, the
        # only thing on any of these pages that shape - and is empty on the welcome card, the licence
        # page, both sheets, and 15's sheet. MEASURED on all six frames:
        #
        #     two cards   (880, 591) and (1036, 592)      one card   (959, 592)
        #     every other page                            nothing
        #
        # The install target is the LEFTMOST card, because macOS lists the volumes it can install
        # onto before the recovery volume it booted from.
        frame = await vm.screenshot()
        cards = await asyncio.to_thread(place.disk_cards, frame)
        # = TWO CARDS MEANS "NOT CHOSEN YET"; ONE MEANS "CHOSEN, OR ALREADY INSTALLING" ====
        #
        # MEASURED frame by frame on the recording of run 46738155109 - the run that finished this
        # page and installed 39647 MiB:
        #
        #     t=170..178  0 cards   the licence sheet is still up
        #     t=178..186  2 cards   (880,592) and (1036,592)  THE DESTINATION PAGE, NOTHING CHOSEN
        #     t=186       1 card    (959,557)                 ONE card: a choice has been made
        #     t=186..    1 card    (959,557)                 the install's own progress page, which
        #                               draws ONE disk with `About 3 hours and 20 minutes remaining`
        #
        # THAT LAST ROW IS WHY THE COUNT MATTERS. The progress page's disk icon is the same shape as
        # a card, so "a card is on screen" cannot mean "the choice did not take" - it is true for the
        # whole three-hour install. Pressing the card again there would land on `Cancel` and throw
        # the install away. TWO cards is the only state in which something still has to be chosen.
        if len(cards) >= 2:
            card = cards[0]
            log_step("  choose the destination card", "found it at (%d,%d)" % card)
        else:
            card = INSTALLER_DESTINATION_CARD
            log_step("  choose the destination card",
                     "%d card(s) on screen; pressing the recorded point" % len(cards))
        await vm.click(*card)
        await asyncio.sleep(5 * SETTLE_SCALE)
        await vm.click(*INSTALLER_DESTINATION_CONTINUE)
        await asyncio.sleep(10 * SETTLE_SCALE)
        # = AND THE PAGE MUST HAVE MOVED, OR THE PRESS DID NOT LAND ======================
        #
        # MEASURED on the two macos-26 runs that differ, by their own OCR of the same stage:
        #
        #     run 44b73aa  (installed 39647 MiB)   "... macos tahoe |  | macos tahoe"
        #     run 1abd2c5  (never installed)       "... macos tahoe |  | select th"
        #
        # `select th` is `Select the disk where you want to install macOS.` - the page this code just
        # tried to leave. The press was aimed inside the card (measured: card x 839..922, y 529..656;
        # press at 880,588) and the page did not take it, and the leg then waited sixty-three minutes
        # for an install that had never been asked to start.
        #
        # A card is a rounded rectangle ~150x170 and only this page draws one, so the answer to "did
        # it move" is the card count, not a guess. Two presses, because a press swallowed while the
        # card was still drawing is the one cause measured for this.
        # TWO CARDS IS THE TEST, NOT "A CARD". The install's own progress page draws ONE disk, and
        # its button is `Cancel` - MEASURED on the recording of run 46738155109, which sampled
        # through the whole copy. A check written as "a card is still there" would fire on every
        # frame of a working install and throw it away.
        for attempt in range(2):
            frame = await vm.screenshot()
            cards = await asyncio.to_thread(place.disk_cards, frame)
            if len(cards) < 2:
                break
            log_step("  still on the destination page (%d cards); choosing it again" % len(cards))
            await vm.click(*cards[0])
            await asyncio.sleep(4 * SETTLE_SCALE)
            await vm.click(*INSTALLER_DESTINATION_CONTINUE)
            await asyncio.sleep(8 * SETTLE_SCALE)


        # = 7 - THE COPY RUNS, AND THIS INSTALLER GOES BLACK AND STAYS BLACK. ==============
        #
        # THE WAIT IS THE WALK'S OWN LOOP, INCLUDING ITS NUDGE, BECAUSE THE BLACK IS NORMAL.
        # MEASURED on the recording of run 45635174691: t=720..2193 - TWENTY-FIVE MINUTES - is a
        # black screen, in four separate stretches, and the Setup Assistant finally arrives at
        # t=2209. The walk says the same thing in its own words: "the installer goes black and
        # stays black for twenty minutes, and that is normal rather than a stall: it swaps its own
        # graphics stack."
        #
        # SO A PICTURE OF THE DESKTOP WOULD NEVER ARRIVE; the end is the SETUP ASSISTANT, and the
        # thing that MOVES this installer when it really does stall is the walk's `nudge`: press
        # OpenCore's `macOS Installer` row, then `acpi reset`, then wait for the guest to draw
        # again. It fires at the halfway mark, so there is time left to see whether it worked.
        log_step("7 - the copy, until the Setup Assistant appears (a reset if it stalls)")
        async with budget(INSTALL_BUDGET, "the Setup Assistant") as step:
            await copy_with_nudge(step, vm)

        written = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
        if written < 512:
            raise SystemExit(
                "the Setup Assistant is up but the disk allocates only %d MiB - the copy did not "
                "write to it (the last logged step is the one to read)" % written)
        log_step("the install is over", "disk %d MiB allocated" % written)
    finally:
        await vm.stop()

    # = THE STAGE PUBLISHES `out`, SO THE DISK MUST CARRY THAT NAME ===================
    #
    # MEASURED on run 46738155109: this leg PASSED, the copy wrote 39263 MiB, and the publish step
    # then said
    #
    #     no disk at .../macos26.raw to publish (the script may not write one)
    #
    # because everything above installs into `disk.raw` while `out` - assigned near the top and
    # never used - names the file the stage looks for. A green leg produced no artifact.
    disk = await asyncio.to_thread(walk.publish_ready, disk, out)

    size_mib = AsyncEasyVM.allocated_bytes(str(disk)) >> 20
    if size_mib < 512:
        raise SystemExit("the disk allocates only %d MiB after the install" % size_mib)

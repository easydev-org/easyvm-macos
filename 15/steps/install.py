#!/usr/bin/env python3
"""macos 15 — the recovery install as a LIST OF PAGES, each waited for exactly once.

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

= THE PAGES, READ OFF THE RECORDING (run 45573892055) ================================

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
DISK_GB = 128  # BY INSTRUCTION, the same as every other leg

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
DISKUTILITY_RECT = (20, 95, 260, 210)
# THE RECOVERY MENU'S CARD. MEASURED on the frame this cluster drew: (719,178)-(1200,620), lit 0.253.
RECOVERY_RECT = (719, 178, 1200, 620)      # the menu's card
# THE ERASE SHEET'S DIALOG. MEASURED on the frame this cluster drew: lit 0.216 over this box.
ERASE_RECT = (720, 440, 1200, 680)         # the erase sheet
# THE INSTALLER'S OWN CARD. MEASURED on the frame this cluster drew: lit 0.124.
INSTALLER_RECT = (560, 130, 1360, 760)     # the installer's Continue card
# THE SETUP ASSISTANT'S TITLE, which is this stage's END - NOT its whole card.
#
# MEASURED, and the card was the wrong rectangle: the assistant's card and the DESKTOP are both
# light grey, so over (560,236)-(1360,840) the two frames differ by only 4.4% - UNDER the 5% cut,
# which means a finished desktop would have been accepted as the Setup Assistant. The title line
# tells them apart: over (700,380)-(1220,470) this pane scores 0.0000 against itself, the DESKTOP
# 0.0846 and the Recovery menu 0.9328.
# = THE RECTANGLE WAS A 90-PIXEL STRIP ACROSS A LINE THAT MOVES FOUR PIXELS =========
#
# MEASURED on run 46801446930's own recording, which HAD REACHED the Setup Assistant and then spent
# forty minutes reporting `waiting for 'setup-assistant' (0.0768 differs)`:
#
#     t=1800 onward   the screen is `Select Your Country or Region` - the page this test wants
#                     whole-frame mean 229.4, EXACTLY the reference picture's 229.4
#
# and 0.0768 is not the page being different. It is the TITLE moving:
#
#     reference picture   title body at y 433..446
#     that run's frame    title body at y 429..442      FOUR PIXELS higher
#
# The rectangle was (700,380,1220,470) - a ninety-pixel strip whose bottom edge cut through that
# title, so a four-pixel window shift moved a third of the strip's content. Measured on those two
# frames: 0.0769, which is the 0.0768 the log printed.
#
# The whole card absorbs the shift: measured 0.0354 on the same pair, and the other two Setup
# Assistant panes in `26` are the same card at the same place. `page-country.png` is the same page
# as this one (measured: identical apart from four pixels of the menu-bar clock).
SETUP_ASSISTANT_RECT = (700, 400, 1250, 475)

# THE `Uninitialized` LINE UNDER THE DISK'S NAME, in Disk Utility's detail header.
# MEASURED on this cluster's own full-screen frames: the line is x 370..452, y 140..158, and it
# is what tells the sparse raw disk apart from OpenCore's boot.img (`GUID Partition Map`).
# = MEASURED: `Uninitialized` IS y 141..147 ON THIS LEG'S OWN REFERENCE =============
#
# The rectangle here was `(370,140,452,158)`: on the right word but with four blank rows below it,
# which is most of why its margin over the title was so thin. MEASURED on the reference picture this
# leg compares against:
#
#     y 112..129   `Apple Inc. VirtIO Block Media`   x 371..691
#     y 141..147   `Uninitialized`                   x 372..443
#
# The title is the SAME for every disk in the list; only this second line differs. 26's rectangle was
# measuring the title instead of the word and erased a 268 MB disk instead of the 128 GiB one (run
# 46791297456), so the boundary between the two lines is the thing this rectangle must not cross.
UNINITIALIZED_RECT = (370, 141, 452, 148)
PAGE_THRESHOLD = 0.01
PIXEL_THRESHOLD = 0.15

# = THE COORDINATES, EVERY ONE FROM `setup.walk` =======================================
RECOVERY_DISK_UTILITY = (837, 514)
RECOVERY_CONTINUE = (1142, 586)
RECOVERY_REINSTALL = (837, 333)

# = THE WINDOW'S OWN CORNER IS THE ORIGIN, MEASURED ON THE FRAME THAT IS ON SCREEN =====
#
# MEASURED on this leg's first local run (2026-12-01T07:08) and on the walk's own frames, and THE
# TWO DISAGREE about where everything in the window is:
#
#     the local run      corner (470,314)   `Erase` at (1270,318)  ->  offset (+800,  +4)
#     the walk's frames  corner ( 60, 46)   `Erase` at me (816,565) ->  offset (+756, +519)
#
# so a fixed point names a different control on each, which is why the erase sheet never opened.
# These offsets are what `place.at()` adds to the corner it FINDS in the current frame.
# THE DISK LIST'S ROW OFFSETS FROM THE WINDOW CORNER, MEASURED full-screen (corner (483,41)):
#   row 1  `Apple Inc. VirtIO Block Media`   at y 106  -> +65
#   row 2  `Apple Inc. VirtIO Block Media`   at y 140  -> +99
ROW_OFFSETS = (65, 99)

# THE MENU PATH THAT REALLY OPENS THE ERASE SHEET. MEASURED: the toolbar icon did nothing five
# times; `Edit -> Erase...` worked first try. Full-screen coordinates.
EDIT_MENU = (198, 13)
ERASE_MENU_ITEM = (200, 92)
# THE DISK LIST'S FIRST ROW, likewise measured from the corner: (470,314) -> the highlighted
# `disk2s1` row at about (470+40, 314+150).
FIRST_DISK_OFFSET = (40, 150)

ERASE_NAME_FIELD = (960, 415)
ERASE_NAME = "Macintosh HD"
ERASE_CONFIRM = (1150, 647)
ERASE_DONE = (1143, 601)

INSTALLER_WELCOME_CONTINUE = (960, 712)
INSTALLER_LICENCE_AGREE = (1005, 713)
# = THE SHEET'S `Agree`, MEASURED ON THIS LEG'S OWN FRAME ============================
#
# MEASURED on run 46680678449's recording (the 3874-frame mp4 of the 3905 s failure). The licence
# sheet is up from t=2 to the end and reads:
#
#     I have read and agree to the terms of the software license agreement.
#     [ Disagree ]   [ Agree ]
#
#     its `Agree`:  x 866..1053, y 446..492   centre (959, 469)
#     this was:     (1018, 520)               <- 51 px BELOW the button
#
# A CLICK AT (1018,520) LANDS UNDERNEATH IT, on the page behind the sheet, so the sheet never closes.
# The leg then waited 3600 s for a Setup Assistant that could not appear - the frame never changed
# once, mean 22.9 for 3874 frames - which is what `waiting for 'setup-assistant' (0.9132 differs)`
# printing the SAME number for fifty-four minutes looks like.
#
# (The page's own `Agree`, behind the sheet, is at (1004,713) and WAS right: measured 988..1021 by
# 708..718. Only the sheet's button was wrong.)
# = MEASURED FROM THIS LEG'S OWN FAILURE FRAME, NOT FROM AN OLDER RECORDING ===========
#
# The value here was `(959, 469)` - a point BETWEEN the sheet's two buttons and ABOVE their row.
# MEASURED on run 46709053488, the run that burned its whole 6000 s copy budget at
# `waiting for 'setup-assistant' (0.9132 differs)`, its own last frame shows the sheet still up:
#
#     Disagree   x 846..955   centre  900
#     Agree      x 964..1073   centre 1018
#     the row    y 509..536    centre  522
#
# A press at (959,469) lands in the 9 px gap between the two buttons and 54 px above them: the sheet
# never closes, the destination page is never drawn, and the copy wait has nothing to see.
#
# THE SHEET IS ALMOST WHERE 26's IS - (1028,523) - which is the check that this is a measurement and
# not a guess: both installers draw this sheet at the same place, and the number that was wrong was
# the one carried over from a recording whose window sat elsewhere.
INSTALLER_LICENCE_SHEET_AGREE = (1018, 522)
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
        # = `virtio-vga`, WITH NO `xres`/`yres` ==========================================
        #
        # MEASURED on this cluster, same installed disk, three devices: `vmware-svga`,
        # `vmware-svga,vgamem_mb=1024` and `virtio-vga` draw the SAME frame - mean 229.4 and
        # the same pixel count. The resolution is NOT chosen by the device: it is
        # `UEFI.Output.Resolution = 1920x1080@32` in the OpenCore `config.plist` inside
        # `boot.img`, and that is why `virtio-vga,xres=1280,yres=800` was measured to change
        # nothing - OpenCore sets the mode after the device has offered its EDID.
        #
        # `virtio-vga` has no `vgamem_mb` property at all (measured: `Property
        # virtio-vga.vgamem_mb not found`), so nothing is set here that could be.
        "-device", "virtio-vga",
        "-audiodev", "none,id=snd0",
        "-device", "usb-audio,bus=xhci.0,audiodev=snd0",
        "-device", "isa-applesmc,osk=ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc",
        "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
        "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:56:4d:01,romfile=,host_mtu=1450",
    ]


# = EVERY CLICK INSIDE A WINDOW IS COMPUTED FROM THE FRAME IT IS ABOUT TO LAND ON ========
#
# MEASURED on the first local run of this leg (2026-12-01T07:08): the erase sheet was never
# opened, because `DISK_UTILITY_ERASE = (1711,56)` - the walk's own coordinate - is right only when
# the window is where the walk's frames had it. This guest draws Disk Utility at (470,314) with its
# `Erase` at (+800,+4) from the traffic-light corner, and the same page on another run had it at
# (60,46) with `Erase` at (+756,+519). A FIXED POINT CANNOT BE RIGHT FOR BOTH.
#
# `place.at()` measures the green button in the frame on screen NOW and returns the offset from it,
# so a click and the comparison that follows agree with each other by construction. When there is no
# window (`place.at` returns None) the caller waits - it does not click into the desktop.
async def click_in_window(vm, step, dx: int, dy: int, what: str) -> None:
    """Click `(dx, dy)` from the window's traffic-light corner, measured in THIS frame."""
    frame = await vm.screenshot()
    point = await asyncio.to_thread(place.at, frame, dx, dy)
    if point is None:
        raise SystemExit("no window to click %r in - the green button was not found on this frame"
                         % what)
    step.note("%s at %r (window corner measured on this frame)" % (what, point))
    await vm.click(*point)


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
    # THE SETUP ASSISTANT IS ALLOWED TO SIT A FEW PIXELS HIGHER OR LOWER THAN ITS PICTURE.
    # MEASURED on run 46801446930: the page was ON SCREEN - whole-frame mean 229.4, exactly the
    # reference's - and this comparison said 0.0768 for forty minutes, because the title had moved
    # four pixels up with the window. Over the title band, a four-pixel shift scores 0.0000.
    # See `walk.SHIFT_PIXELS` for the measurement and why every reference here can need it.
    shift = 6 if name == "setup-assistant" else 0
    return walk.one_picture(frame, STEPS / ("reference/page-%s.png" % name), rect,
                            threshold=PIXEL_THRESHOLD, shift=shift)


async def wait_setup_assistant(step, vm: AsyncEasyVM) -> None:
    """WAIT FOR THE SETUP ASSISTANT - BY ITS PICTURE, NOT BY ITS WORDS.

    = THE END OF THIS STAGE IS A PAGE, SO IT IS COMPARED AS ONE ========================

    This used to read the screen with OCR and look for any of five phrases (`select your country or
    region`, `how do you want to connect to the internet`, ...). MEASURED on the very frames this
    repository keeps, that test is the weakest thing in the leg:

        `Press any key` read as `press any key to boot CD or DUD`
        the same line, cropped, read as `... boot TROM CD or DVD`, and on two frames as an EMPTY
        string

    An end-of-stage test that can return an empty string is a test that can time the leg out on a
    page that IS on screen. So the pane is compared as a PICTURE over a fixed rectangle, the same
    way every other page in this leg is compared - `page-setup-assistant.png` is the first pane,
    `Select Your Country or Region`, captured from the run that walked this family by hand
    (docs/LOCAL-WALK-MEASURED.md) and confirmed in ENGLISH.

    MEASURED against the other four pages of this leg, so none of them can be mistaken for it:

        vs diskutility 0.9573   vs erase 0.9545   vs installer 0.9524   vs recovery 0.9368

    = AND IT IS THE WHOLE CARD, NOT A STRIP ===========================================

    SETUP_ASSISTANT_RECT covers the assistant's card (see the constant) - the title, the list and
    the `Back`/`Continue` row - because the list scrolls to whichever country is highlighted and a
    narrower box would depend on that.
    """
    # = THE POINTER MOVES BEFORE EVERY SCREENSHOT, AND THAT IS NOT DECORATION ===========
    #
    # This was written as a bare `while True: screenshot()` and MEASURED on run 46630889361: the
    # comparison read `0.9806 differs` for SEVENTY MINUTES without moving by a single digit. That is
    # the signature `walk.wait_for_page` already documents from pearos run 46426659587 - "a first-page
    # wait read a constant 0.0560 for its whole 900-second budget and the frame it uploaded had a
    # MEAN OF 0.1 - a completely black screen". The copy takes hours, macOS blanks the session, and a
    # blank draws no page, so no picture can match however long the wait runs.
    #
    # So the wait is `walk.wait_for_page`, which clicks the bottom edge of the frame - where nothing
    # can be pressed - before each comparison. It also prints the number on every poll, so a falling
    # value says the page is arriving and a still one says the screen is not being drawn.
    # `words=True`: THIS WAIT IS THE ONE THAT NEEDS THE SCREEN'S WORDS.
    #
    # MEASURED on run 46801446930: it printed `waiting for 'setup-assistant' (0.0768 differs)` for
    # forty minutes, and a number that close to the 0.01 threshold cannot say whether the page is a
    # hair of anti-aliasing away or an entirely different screen. The words can. Every poll now
    # prints both, which is how macos-26's loop found `select th` standing where an install should
    # have been.
    await walk.wait_for_page(step, vm, "setup-assistant",
                             lambda f: diff_from(f, "setup-assistant"), poll=20.0, words=True)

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

    out = work / os.environ.get("out", "macos15.raw")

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

        # = 2 - DISK UTILITY: GO FULL-SCREEN, THEN WAIT FOR THE PAGE. ===================
        #
        # = THE ORDER HERE IS A MEASURED FAULT, AND IT COST RUN 46601469436 A 300 s TIMEOUT ==
        #
        # `page-diskutility.png` was cut from a FULL-SCREEN frame, and so is DISKUTILITY_RECT
        # (20,95)-(260,210). MEASURED on this cluster's own frames: while the window is still
        # windowed, that box is LIT 0.0000 and the disk list is at (420,350)-(670,480), lit 0.2408.
        # So a wait for `diskutility` placed BEFORE the full-screen step could never be satisfied -
        # the CI log says `waiting for 'diskutility' (0.4503 differs)` until the budget ran out.
        #
        # The full-screen comes first and the wait follows it.
        log_step("2 - Disk Utility")
        log_step("  full-screen it (the green traffic-light button)")
        frame = await vm.screenshot()
        corner = await asyncio.to_thread(place.window_origin, frame)
        if corner is None:
            raise SystemExit("Disk Utility's window is not on screen - no green button found")
        await vm.click(corner[0] + 6, corner[1] + 6)   # the green button's own centre
        await asyncio.sleep(6 * SETTLE_SCALE)
        async with budget(PAGE_BUDGET, "Disk Utility") as step:
            await walk.wait_for_page(step, vm, "diskutility",
                                     lambda f: diff_from(f, "diskutility"), work)
        # = THE TWO DISKS. MEASURED: the first row is the sparse raw disk (`68.72 GB` here,
        # `Uninitialized`, `disk0`); the second is OpenCore's boot.img (`268.4 MB`,
        # `GUID Partition Map`, `disk1`). ONLY THE UNINITIALISED ONE IS THE INSTALL TARGET, and the
        # walk tries each row until the detail line says so.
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
            # = THE DISK IS RECOGNISED BY ITS DETAIL LINE, AS A PICTURE - NOT BY OCR ==========
            #
            # The line under the disk's name reads `Uninitialized` for the sparse raw disk and
            # `GUID Partition Map` for OpenCore's boot.img. OCR was tried and MEASURED unreliable on
            # frames this leg really produces (`CD or DVD` read as `CD or DUD`, and two prompt frames
            # returned an EMPTY string), so the same rule as every other page applies: compare
            # `page-uninitialized.png` over UNINITIALIZED_RECT.
            if diff_from(frame, "uninitialized") <= 0.05:
                step.note("row at +%d px says `Uninitialized` - that is the target disk" % dy)
                chosen = True
                break
            step.note("row at +%d px is not the uninitialised disk" % dy)
        if not chosen:
            raise SystemExit("no disk in the list reported `Uninitialized`")

        # = ERASE IS REACHED THROUGH THE MENU, NOT THE TOOLBAR. MEASURED, five times: clicking the
        # toolbar `Erase` icon and the `Partition` icon - both of which LOOK enabled - did nothing,
        # while `Edit -> Erase...` opened the sheet on the first try. The toolbar icon sits at
        # (1690,63) full-screen; this is the menu item.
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
        log_step("6 - the installer")
        async with budget(PAGE_BUDGET, "the installer") as step:
            await walk.wait_for_page(step, vm, "installer",
                                     lambda f: diff_from(f, "installer"), work)

        # = THE WINDOW IS DRAWN BEFORE IT IS INTERACTIVE - THE SAME WAIT 26 ALREADY HAS ======
        #
        # MEASURED on run 46731843204 (the run that had just been given the corrected sheet
        # coordinate): it pressed `welcome Continue` at (960,712) - the centre of this leg's own
        # 2033 blue pixels - 5 s after the page arrived, then pressed the licence, the sheet and the
        # destination card, and spent the whole 6000 s copy budget at
        #
        #     waiting for 'setup-assistant' (0.9132 differs)
        #
        # 0.9132 is the SAME NUMBER the previous run printed to the last digit, and it is not the
        # licence sheet (0.9175) or the welcome card (0.9509): it is a frame that never moved once.
        # Every press landed on nothing.
        #
        # 26 measured this exact fault and already carries the answer: THE INSTALLER DRAWS ITS CARD
        # FIRST AND ONLY THEN BECOMES THE KEY WINDOW, so a press in that gap is delivered to no
        # window at all. 26 waits 25 s for the lights to light up; this leg never had the wait, and
        # its 5 s settle was far too short for the same event.
        log_step("  let the installer window become active")
        await asyncio.sleep(25 * SETTLE_SCALE)

        log_step("  welcome Continue")
        await vm.click(*INSTALLER_WELCOME_CONTINUE)
        await asyncio.sleep(8 * SETTLE_SCALE)
        # = `welcome Continue` IS FOLLOWED BY A LOADING STEP THAT 26 DOES NOT HAVE =======
        #
        # MEASURED on this leg's own recording, half a second per frame: after the press the card
        # dims and reads `Loading Installation Information...` for about four seconds, then comes
        # back to the welcome card with Continue grey, and only THEN draws the licence page. An
        # eight-second sleep - what was here - lands during the loading or on the greyed welcome
        # card, so this press went to nothing and every press after it inherited the mistake.
        #
        # The press is repeated until the licence page's own `Agree` button is on screen, which is
        # how the page announces itself: `page-terms.png` cannot be used for this (measured, its mean
        # is 228.5 - it is a LIGHT-theme picture of some other build, not this dark installer).
        log_step("  agree to the licence")
        # = THE TWO THINGS THE RECORDING SAYS ABOUT THIS WAIT ===============================
        #
        # MEASURED on this leg's own recording (run 46709053488, 6243 s), one frame a second through
        # the whole of this step:
        #
        #   1  `Continue` puts up `Loading Installation Information...` and takes TEN TO TWENTY
        #      SECONDS over it. MEASURED as the brightness of the bar's own row
        #      (830..1095, 425..470): 131 while it is up, 47 when it is gone. This leg has no such
        #      step visible in 26, and 26's eight-second sleep is enough there and not here.
        #
        #   2  THE SHEET ARRIVES ABOUT 22 s AFTER `Continue`, not five. Pressing `Agree` at +8 s and
        #      +13 s - what this leg did - presses a page that is not drawn yet, and every press after
        #      that inherits the miss. The measurement that this really happens: in the recording the
        #      sheet's `Agree` keeps a brightness of 124.1 for all 24 frames either side of the press,
        #      i.e. ITS BUTTON WAS NEVER PRESSED, and the sheet is still up when the recording ends.
        #
        # So the wait is driven by what is on the screen, not by a number of seconds: press `Agree`
        # while the licence page is up, and stop the moment the sheet is found. Nothing is pressed
        # while the loading bar is up, which is what produced the repeat loading cycles in that
        # recording - three of them, one per press that landed on the greyed card.
        # PRESS `Agree` AT MOST ONCE PER SIGHTING, NOT ON A TIMER.
        #
        # The recording shows the same loading bar three separate times - one for each press that
        # landed on the greyed welcome card - so a press on a timer is what CREATED the cycles. Here
        # the loop only looks, and presses `Agree` when the licence page is drawn and no sheet is up
        # yet, which is the one state that press belongs to.
        point = None
        pressed = 0
        for _ in range(40):
            frame = await vm.screenshot()
            point = await asyncio.to_thread(place.sheet_agree, frame)
            if point is not None:
                break
            if pressed < 3 and not await asyncio.to_thread(place.loading_bar, frame):
                await vm.click(*INSTALLER_LICENCE_AGREE)
                pressed += 1
            await asyncio.sleep(2 * SETTLE_SCALE)
        log_step("  agree in the sheet")
        # = THE SHEET ARRIVES LATER THAN THE CLICK THAT EXPECTS IT =======================
        #
        # MEASURED on this leg's own recording (run 46709053488, 6243 s), frame by frame at half a
        # second: after `welcome Continue` the installer draws
        #
        #     Loading Installation Information...        for about four seconds
        #     ...and then comes back to the welcome card, with Continue GREY
        #
        # 15 has this intermediate step and 26 does not. The code slept eight seconds after the press
        # and then pressed `Agree` on the LICENCE PAGE - which had not been drawn yet - and the sheet
        # it was aiming for only appeared fifteen seconds after THAT. Every press in this sequence was
        # aimed at a page one step behind, and the leg then waited its whole budget at
        # `waiting for 'setup-assistant' (0.9132 differs)` - a number that matches these frames
        # (0.9136 measured on them), i.e. the sheet still up.
        #
        # So the sheet is waited for, and its button FOUND in the frame that has it. The measured
        # signature - two similar buttons a few pixels apart with less running text above them than a
        # licence page has - selects exactly the sixteen sheet frames of that recording and none of
        # the forty-four before them, and returns nothing on any macos-26 page.
        point = None
        for _ in range(20):
            frame = await vm.screenshot()
            point = await asyncio.to_thread(place.sheet_agree, frame)
            if point is not None:
                break
            await asyncio.sleep(2 * SETTLE_SCALE)
        if point is not None:
            log_step("  agree in the sheet", "found the buttons at (%d,%d)" % point)
            await vm.click(*point)
        else:
            log_step("  agree in the sheet", "no sheet in 40 s; pressing the recorded point")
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


        # = 7 - THE COPY RUNS, and this stage ends at the SETUP ASSISTANT. =================
        log_step("7 - the copy, until the Setup Assistant appears")
        async with budget(INSTALL_BUDGET, "the Setup Assistant") as step:
            await wait_setup_assistant(step, vm)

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

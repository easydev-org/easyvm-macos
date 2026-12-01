# WHAT A REAL macOS 15 INSTALL LOOKS LIKE, MEASURED ON THIS CLUSTER

Recorded 2026-12-01 while walking the leg by hand against a real daemon (`/api/command` +
`screenshot`), because two rounds of CI had failed on geometry that the recording could not settle.
Every number below is from a frame this run drew.

## THE SEVEN STAGES, WITH REAL TIMINGS

    t≈120 s   the Recovery menu (`Recovery` in the menu bar, four rows, Continue)
    t≈135 s   Disk Utility, WINDOWED at (411,264)-(1510,845)
    ~10 s     full-screen it - THE GREEN BUTTON IS THE STEP EVERYTHING ELSE DEPENDS ON
    ~20 s     select a disk, read `Uninitialized`, press Erase
    ~30 s     the Erase sheet, name a volume, confirm, Done
    ~15 s     close Disk Utility (`meta_l+q`), the Recovery menu comes back
    ~2.8 h    `Reinstall macOS Sequoia` -> Continue -> Agree -> Agree -> pick the disk -> the copy

## THE SIX THINGS THE WALK KNOWS AND A FIXED COORDINATE DOES NOT

1.  **THE WINDOW MUST BE FULL-SCREENED FIRST.** Windowed, the same page has its `Erase` at
    (+756,+519) from the window corner; full-screen, at (1690,63). MEASURED both. Every rectangle
    and every click after this step is wrong unless it is done.

    The green button is found by COLOUR - rgb ~(40,200,64), which the walk itself uses
    (`at_color [40, 200, 64]`). MEASURED on two frames: (60,46) and (474,281). The screenshots are
    colour (Disk Utility is 1.2% non-grey), so this works; a grayscale screenshot would not.

2.  **THERE ARE TWO DISKS AND ONLY ONE IS THE TARGET.** Selecting the first row showed
    `68.72 GB / Uninitialized / disk0` - the sparse raw disk. The second showed
    `268.4 MB / GUID Partition Map / disk1` - that is **OpenCore's boot.img**, not a disk to
    install on. The walk tries each row until `Uninitialized` appears; so must this.

3.  **ERASE ON AN UNINITIALISED DISK IS REACHED THROUGH THE MENU, NOT THE TOOLBAR.** Clicking the
    toolbar `Erase` icon and `Partition` icon - both of which LOOK enabled - did nothing at all, five
    times. The menu bar's `Edit -> Erase…` (⌘E) opened the sheet on the first try. The toolbar button
    is (1690,63) full-screen; the menu item is at (200,92).

4.  **THE ERASE SHEET ARRIVES WITH A NAME.** `Name: Untitled` is already filled and the `Erase`
    button is enabled - so the walk's `backspace` + type is not needed here, though typing over the
    selection is harmless. `Format: APFS`, `Scheme: GUID Partition Map` are already what this leg
    wants.

5.  **THE DESTINATION PAGE SHOWS BOTH DISKS.** `Untitled (68.51 GB total)` is the target,
    `macOS Base System (2.88 GB)` is the installer medium. Pick the first.

6.  **THE COPY IS HOURS, NOT MINUTES.** The installer said `About 2 hours and 52 minutes remaining`.
    Any budget under three hours will fail a working install - the walk's own stage `timeout` is 180
    minutes for this reason.

## WHAT THIS MEANS FOR THE PORT

    place.window_origin()      find the green button, then full-screen before anything else
    the two-disk choice        try each row, keep the one whose detail says `Uninitialized`
    Erase                      the MENU, not the toolbar
    the copy                   a real budget of hours, and the Setup Assistant as the end

## AND ONE THING ABOUT THE DISK

The guest allocated the whole sparse raw file (65536 MiB of a 64 GiB disk) as soon as the copy
started - so `allocated_bytes` is not a progress signal for this leg, only a floor check at the end.

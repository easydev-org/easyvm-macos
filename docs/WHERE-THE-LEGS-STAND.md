# WHERE THE FIVE LEGS STAND, AND WHAT WAS MEASURED TO GET HERE

2026-12-01. Every number below was read off a run or a frame, not recalled.

## THE FIVE LEGS

    windows-ltsc   PASSED in 1041 s    commit f6105c4
    windows11      PASSED in 1326 s    commit f6105c4
    windows10      install running     commit f6105c4
    macos-15       copy running        commit 9c94e96   (step 7, ~3 h budget)
    macos-26       NOT STARTED         it has no pictures of its own yet

## WINDOWS: WHAT THE THREE FAILURES WERE, AND WHAT FIXED EACH

1. **`NameError: OOBE_BUDGET`** - 9e03b78 introduced the name, used it in `run`, never defined it.
   The leg died 16 s in, AFTER the boot and AFTER the progress page, so the log above it looked
   healthy. Fixed by defining it, and a static test now asks every leg whether it reads anything it
   never binds.

2. **`Installing` was declared 9 s after the boot, on the TianoCore splash.** The band 0.3..2.0 was
   meant to exclude the firmware; the splash is mean 1.15, inside it. The test is now TWO
   measurements that must agree - a DARK frame (mean <= 2.0) whose ink reaches y >= 900 - because
   the progress page draws its last line at y≈939. MEASURED over the recordings: 419 frames of
   windows 11 and 187 of ltsc accepted, none of the firmware, the desktop or the OOBE.

3. **The DVD was put second, and the firmware stopped on its menu.** I changed the order to
   disk=0/DVD=1 after a qemu-10.2 test with a NetBSD ISO where an empty disk fell through to the
   ISO. MEASURED on the runner's own OVMF (run 46621166655, ltsc, 2404 frames): it does NOT fall
   through - it stops on `Please select boot device:` for the whole 2400 s budget, with the empty
   disk highlighted. ltsc went from PASSED 872 s to FAILED 2689 s. The order is DVD=0 again, and
   `boot_menu_showing` now recognises that menu (ink stops above y=760, h 250..380) and answers it
   with DOWN then ENTER, because its first row is the unbootable disk.

## MACOS: THE PICTURES ARE FRAMES THIS CLUSTER DREW

`15/steps/install.py` and `15/steps/ssh.py` compare pictures over their own rectangles. There is no
OCR left in the leg.

    install:  recovery  diskutility  erase  installer  setup-assistant  uninitialized
    ssh:      country  transfer  languages  accessibility  privacy  account  apple  terms
              location  timezone  analytics  screentime  look  update  welcome  desktop
              settings  remote-login

THE THIRTEEN SSH PANES WERE CAPTURED BY WALKING THE WIZARD BY HAND on the sandbox pod, one frame at
the moment each was on screen. Verified: every pane scores 0.0000 against itself and the nearest
OTHER pane is 0.0285 away, against a 0.012 cut.

THREE THINGS THE WALK DID NOT KNOW, all found by walking it:

  * `Written and Spoken Languages`, `Transfer Your Data to This Mac`, `Data & Privacy`,
    `Create a Mac Account`, `Enable Location Services`, `Select Your Time Zone`, `Analytics`,
    `Screen Time`, `Choose Your Look`, `Update Mac Automatically` - the walk's word lists only get
    some of these right.
  * `Welcome to Mac` is a page BETWEEN the wizard and the desktop: a black screen with one
    `Continue` at (960,974), and nothing happens until it is pressed.
  * The `Keyboard Setup Assistant` is up ON the first desktop, `Quit` at (1221,823); it takes the
    keystrokes meant for Spotlight.

## THE SSH PATH WAS PROVEN ON THIS CLUSTER, NOT JUST WRITTEN

Walking to the desktop and then doing what `ssh.py` does:

    Spotlight -> System Settings -> search "remote login"
    -> the result row is `Remote login` at (677,335); (677,303) is `Sharing`
    -> the sheet opens with the switch OFF
    -> the switch is at (1145,353); after it the sheet reads `ssh vmuser@172.30.0.2`

    $ ssh sw_vers -productVersion   -> 15.8.3
    $ ssh id -un                    -> vmuser
    $ ssh diskutil list | head -5   -> /dev/disk0 ... 68.7 GB
    $ ssh pmset -g custom           -> hibernatemode 3      <- the desktop default

Then the cleanup `ssh.py` runs:

    $ sudo pmset -a hibernatemode 0 autopoweroff 0
    $ rm -f /private/var/vm/sleepimage /private/var/vm/swapfile*
    -> hibernatemode 0, /private/var/vm/ empty, df -h / 10 GiB of 64 GiB

## THE DISK AND ITS SIZES, MEASURED

The question was whether `discard=unmap` belongs on the install stage. It does not, and the
difference is 15 GiB:

    install stage (no discard)     64 GiB apparent, 32.9 GiB allocated, zstd -3 -> 26.1 GiB
    ssh stage  (WITH discard)      64 GiB apparent, 17.6 GiB allocated, zstd -3 -> 12.7 GiB

MEASURED by booting the SAME disk twice on the sandbox pod: once with the bare
`file=disk.raw,if=none,format=raw`, once with `discard=unmap,detect-zeroes=unmap` added. The
second boot reclaimed 15.2 GiB by itself - the sleep image the first boot's cleanup had deleted was
still occupying host blocks until a boot with `discard` let the guest hand them back. The system
booted normally and sshdd answered on both.

So the two stages legitimately differ: `15/steps/install.py` has no `discard`, `15/steps/ssh.py`
has it. That is also the shape the original `setup.walk` / `ssh.walk` pair had.

## WHY MACOS-26 CANNOT REUSE ANY OF THIS

`page-*.png` IS A MEASUREMENT OF ONE GUEST. 26 draws its own panes. MEASURED from the only
successful 26 run there is (45635174691, 2026-11-25, 2981 frames):

    macos-15  title centred, y≈430        Continue at (1306,810)   Back at the bottom
    macos-26  title LEFT-aligned, y≈421   Continue at (1278,795)   Back is a round button at
                                                                   the top left, (596,275)

AND THAT RUN NEVER ENTERED THE WIZARD. Its log ends:

    === the Setup Assistant is on screen, which is what this stage exists to reach
    saw "select your country or region"

- it stopped at pane one, because that is where 26's INSTALL stage ends. There is no 26 wizard
  footage anywhere, so 26's ssh stage has to capture its own frames from its own install first.

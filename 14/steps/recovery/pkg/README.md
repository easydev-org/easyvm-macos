# Vendored install packages from dockur/macos (MIT License)

`skipsetup.pkg` and `admin.pkg` are taken **verbatim** from
[dockur/macos](https://github.com/dockur/macos) (`assets/install/package/`, MIT License,
Copyright (c) dockur). They are the exact packages that repository's proven unattended macOS install
hands to `installer -pkg -target`, and they exist here for one measured reason:

  A bare `cp`/`touch` of `.AppleSetupDone`, the user record and `kcpassword` into the mounted target
  during startosinstall's prepare phase does NOT survive to first boot - the APFS `/private/var` is a
  firmlink into the Data volume, and a raw write lands on the wrong side of the volume group. The disk
  then boots to the Setup Assistant with no admin and no agent. `installer -pkg` writes into the Data
  volume correctly, which is why dockur's install reaches a desktop.

- `skipsetup.pkg` - lays `.AppleSetupDone` + `.buddy`/`.skipbuddy` and generates the Setup Assistant
  preference plist, so Setup Assistant never launches.
- `admin.pkg` - creates the `admin`/`admin` account, adds it to the admin group, sets autologin.

They are used UNMODIFIED. This leg's account is `admin`/`admin` (install.py's EASYVM_ADMIN_USER/PASS
default), which matches them. If the account ever changes, these packages must be rebuilt (dockur's
`.github/workflows/package.yml` shows how, on a macOS runner with `pkgbuild`/`productbuild`).

SHA-256 (recorded so a silent change is visible):

    skipsetup.pkg  80b2f5abaf7db5fb2a724f639e9cc5b2740bfef8099a5b9848d08279842f1118
    admin.pkg      2094cd9efe2cbf94d8e4e0bbfcaa51fe2cb821e74517bcd17cd26bbc54fdda0e

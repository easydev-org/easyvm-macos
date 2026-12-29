# easyvm-macos

Walkthroughs and CI for **macOS** guests, driven by
[`easydev-org/easyvm`](https://github.com/easydev-org/easyvm).

## What lives here

| Directory | Release |
|---|---|
| `15/` | macOS Sequoia 15 |
| `26/` | macOS Tahoe 26 |

Each holds `steps/`: the `.walk` files for `setup`, `ssh`, `vm-configure` and `dev`, plus the shell
scripts those stages run inside the guest and the reference images they compare against.

`macos.yml` and `macos26.yml` are two chains rather than one, because the two releases pull DIFFERENT
assets - a different recovery image and a different firmware, with different identities baked into it.

```sh
gh workflow run macos26.yml -f disks_repository=easydev-org/easyvm-macos -f from_tag=macos26
```

## What lives elsewhere, on purpose

The **engine** - the daemon, the qemu argument builder, the OpenCore assembly - is in
`easydev-org/easyvm`. The **CI machinery** is too: both workflows call
`easydev-org/easyvm/.github/workflows/stage.yml@main`.

Disks pull from and publish to this repository's own ghcr package, `easydev-org/easyvm-macos`.

## Booting macOS with easy-hypervisor (ehyp)

`ehyp-smoke-macos14diag.yml` (and the 15/26 twins) boot a published disk with ehyp. Two paths:

| input | boot path |
|---|---|
| `ocless: false` (default) | OpenCore `boot.img` as before (OpenCore + `boot.efi`) |
| `ocless: true` | **no OpenCore**: `xnu-loader.efi` (easy-hypervisor `loader/macos-xnu`) as `BOOTX64.EFI`, `BootKernelExtensions.kc` / `arv_root_hash` / `arv_manifest` / `boot-args.txt` extracted from the disk's APFS Preboot volume and placed on a bare ESP |

With `ocless=true` the action builds the loader from `easy-hypervisor@ehyp_ref`, runs
`scripts/fetch-pyfsapfs-wheel.py` (PyPI `libfsapfs-python` wheel; Ubuntu 24.04's
`python3-fsapfs 20201107` cannot decrypt APFS key bags on OpenSSL 3.0), extracts the boot files
with `scripts/extract-macos-boot.py`, and builds the ESP with easy-hypervisor
`scripts/mk-macos-ocless-esp.py`. It boots with the macOS recipe (vcpus=4, AppleSMC, virtio-vga,
`mperf_fix`, MADT both+cpus) and gates on the desktop screenshot.

```sh
gh workflow run ehyp-smoke-macos14diag.yml -R easydev-org/easyvm-macos --ref main \
  -f from_tag=macos14-slim -f ocless=true -f ehyp_ref=feat/win-mac-on-main
```

`wait_agent` defaults to `false` in the macOS smoke workflows: ehyp removed the reverse
easyvm-agent channel (EVRP over evio-channel replaces it).

Design/measurement notes: `easy-hypervisor` `docs/rust-macos-loader.md` (sections 7–8) and
`docs/applesmc-report.md`.

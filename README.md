<!--
SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
SPDX-License-Identifier: GPL-3.0-or-later
SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>
-->

# cuems-iso

The recipe of the **base image**: one Debian 12 system that is installed on a
build box, sealed, captured with Clonezilla, and written to every FormitGo box.
The image holds no identity; each box makes its own at its first boot
(cuems-common, `docs/first-boot.md`).

**State: written, never run on a box.** Everything is tested on made-up file
trees only. The one manifest is a **trial** one: it declares what is still
missing, and the install refuses to make an image to capture while anything is.

## The order of an image

1. Install Debian 12 on the build box:
   `recipe/render-preseed --org-key ORG.pub --root-size-mb N > preseed.cfg`,
   then boot the installer with it. **You choose the disk and confirm erasing it.**
   It prints a **build token**; keep it for the next step. Language, time zone
   and keyboard are set here, and only here.
2. From the workstation, packages and born state:
   `recipe/install --host root@BOX --box-token TOKEN --manifest images/ID.json --debs DIR [--trial]`
3. **Do not boot it again.** From a live system, with the disk mounted:
   `sudo recipe/seal --root /mnt/target`
4. `sudo recipe/image-check --root /mnt/target --manifest images/ID.json --site-names SITES.txt --deny-uuids UUIDS.txt --org-key ORG.pub`
5. Capture with Clonezilla only if the check says the disk may be captured.

## `install`

It checks every local package against the checksum in the manifest, copies them
with the box side (`recipe/on-box`) and runs that once, as root, on one
connection: installing cuems-common replaces the box's SSH host keys and closes
root login. The box side installs everything in one apt run, sets the born state
(`cuems-set-role controller`, access point not armed, cuems-nodeconf off,
olad on),
chooses the boot and shutdown screen and stops the services. For the screen it
selects the Plymouth theme `formitgo` (cuems-common brings it and selects it in no
package script), and writes `/etc/default/grub.d/cuems-boot-screen.cfg`: `splash`,
`loglevel=3` and a still cursor on the kernel line (the recovery entry takes them
off again), the theme's black picture with the Stagelab logo on GRUB for two seconds
(Shift held from power-on, or one Esc, brings the menu; cuems-common's `09_cuems_esc_menu` does it), no "Loading Linux" lines. It runs
`update-initramfs -u -k all`, `update-grub` and cuems-common's `cuems-grub-quiet`.
Packages that hold no such theme make the install fail. With `splash` on the
kernel line cuems-common also keeps the last splash picture on the screen until the
video compositor shows, and tty1 has no login (the other consoles do: Alt+F2; the cursor is
off on all of them, `setterm --cursor on` brings it back).

**Companion** (Stream Deck keys) and the **power bridge** are not in the FormitGo 1.0
image: a site that uses them gets them installed when it is commissioned (Ion
2026-12-17). The image keeps the three libraries Companion's installer would otherwise
fetch with apt (`libusb-1.0-0`, `libudev1`, `libfontconfig1`), because the boxes take no
updates. The recipe can still put Companion in an image: it is no
package: the manifest's `companion` pins the installer bundle (`sha256`) and the files
it leaves in `/opt/companion` (`tree_sha256`), and the box side runs the bundle's own
`install-companion.sh`. The standard keys (cuems-fleet `bin/companion-standard`) are
still put on each box when it is commissioned. To take a new bundle: its `sha256`, and
`recipe/lock --companion --root DIR` on a folder where the bundle's
`companion-*-linux-x64.tar.gz` was unpacked under `opt/companion` (`tar -xpzf`).

It does not change the running network, reboot, arm the
first boot or apply platform settings. **Do not reboot the box afterwards.**

**First contact with the box.** The workstation does not know the new box's SSH
key, and `install` never accepts an unknown one. The box has no user or password
to log in with, so the Debian install leaves the key's fingerprint on its login
screen. Before `install`:

    ssh-keygen -R BOX
    ssh -o HostKeyAlgorithms=ssh-ed25519 root@BOX true

The first line drops what an earlier build at that address left. At the second,
**compare the fingerprint ssh shows with the one on the box's screen**, and
answer `yes` only if they are the same. The seal removes the line from the
screen. (UNTESTED on a box.)

**At the installer's partitioner**, if it shows its menu instead of asking for the
disk (the USB stick counts as a second disk): `Guided partitioning`, then
**Guided, use entire disk** (never "largest continuous free space"), then the
box's disk.

**It runs only on the box made for this build**: the installer left the token in
`/etc/cuems-build-box`, and the box side refuses a box without it (a mistyped
address would otherwise reach any fresh Debian 12).

Without `--trial` it refuses a manifest with a gap, an id that is not
`base-bookworm-<YYYYMMDD>.<n>`, an unnamed kernel or apt snapshot, a package
that is not released or does not come from a directory called `rc1_packages`, a
manifest that is not a committed file of this repository, and any change or
untracked file under `recipe/` or `images/`. The `released` label is still
written by hand: nothing checks it against a signed release index.

After a first install, `sudo recipe/lock --root /mnt/target` prints the package
list that goes into the manifest's `packages`.

## `make-usb`: the installer stick

    recipe/make-usb --iso debian-12-amd64-netinst.iso --sha256sums SHA256SUMS \
        --signature SHA256SUMS.sign --org-key ORG.pub --root-size-mb N --out OUT.iso

It makes a copy of the official image that holds the answer file and a first menu
entry, **Instalar CUEMS**: nothing to type at the box. It replaces serving the file
over the network (`render-preseed`, then `url=…` typed at the installer's menu).
The menu waits for a person, the installer asks which network port (choose the
cabled one: on the N97 box tried, `enp2s0`, the case's LAN2; the list may not
have it preselected) and still asks which disk, and the network
is still needed for the packages. **Boot it in UEFI mode** (the entry is in the
UEFI menu only). `OUT.iso` and `OUT.iso.token` hold this build's
token (`recipe/install --box-token`): private, never in git, one image per build
box. Needs `xorriso`, `bsdtar` (`libarchive-tools`) and `debian-keyring`. Write it
with `dd`, after checking the device: it erases the
stick. Proven in a virtual machine (`tests/vm/preseed_vm.py --stick`); not yet on
a box.

## `seal`

Removes what no two boxes may share (SSH host keys, TLS keys and certificate,
power-bridge key, machine-id, DHCP leases, random seed, logs, journals,
histories, package lists, the service account's cache in
`/var/lib/cuems/.cache`, Companion's identity and settings in `/var/lib/companion`), writes `settings.xml` and `network_map.xml` with
placeholders from `recipe/templates/`, sets the host name to `localhost`, and
**creates the file that arms the first boot, last**.

It refuses (exit 2, nothing changed) the running system, a folder on the same
file system as the running system, **anything mounted inside the disk** other
than its EFI partition (a bind of `/proc` or `/tmp` left from a chroot is not
the disk), an EFI partition not mounted at `boot/efi`, a disk the recipe did not
make, another `cuems-utils` than the settings template's, a library with
projects or media, and a symbolic link where it expects a directory. No path it
touches goes through a symbolic link (`recipe/lib/imagetree.py`). Under
`var/log` the files go and the directories stay.

## `image-check`

The gate. It changes nothing and never prints a secret value. It reports:
identity left on the disk; keys and secrets; login accounts and passwords that
are not allowed; client data; development leftovers; files that no package owns
and the manifest does not name; packages that differ from the manifest; a trial
install; a Companion that is not the pinned one, is not enabled or has run since the
seal; a missing VA-API video driver for a platform (`iHD` for the Intel boxes,
`radeonsi` for the FP530: without it every video layer decodes in software);
and a disk that is not ready for its first boot.

Exit codes: `0` may be captured, `1` may not, `2` usage (or it was pointed at the
running system), `3` nothing wrong found but a check could not be made.

**This repository is public.** The names of sites (`--site-names`), any uuid
that must not appear (`--deny-uuids`) and the organisation's public key
(`--org-key`, taken from outside the disk, which cannot vouch for itself) are
given when it runs. Without any of them the answer is "incomplete" (exit 3); an
empty uuid file says there are none.

The manifest is a JSON file with:

- `packages`: `{"name": "version", …}`, every installed package;
- `generated`: `[{"path": …, "writer": …}]`, the files under `/etc/cuems`,
  `/opt`, `/usr/local`, `/home` and `/root` that no package owns and that the
  install makes on purpose. `path` is relative; `*` matches within one name and
  never reaches into a deeper directory.

## Not verified

- The preseed on a real installer (debconf accepts its syntax; the partition
  recipe has not run).
- The install on a real box. That the whole package set installs together was
  only simulated with apt against Debian 12's indexes.
- That `image-check` raises no false alarm on a real install: it has only seen
  made-up trees.
- That the live system used for sealing has `python3`.
- The lock lines of the video drivers (`va-driver-all`, `intel-media-va-driver`,
  `i965-va-driver`, `mesa-va-drivers`, `libigdgmm12`, `libva-wayland2`, `vainfo`)
  and of `curl` and `jq` (with `libjq1`, `libonig5`)
  were read from Debian 12's indexes, not from an install: the next `recipe/lock`
  confirms them, and `vainfo` on an N97 and an FP530 from the image shows that
  hardware decoding works.

## Tests

`python3 -m pytest tests/`. They need no root and touch only temporary folders.

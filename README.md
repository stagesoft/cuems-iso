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

**State: being written.** `seal` and `image-check` exist and are tested on
made-up file trees only. The install itself (preseed, install script, manifest)
is not written yet. Nothing here has run on a box.

## The order of an image

1. Install Debian 12 on the build box. *(not written yet)*
2. Run the install script: packages and born state. *(not written yet)*
3. **Do not boot it again.** From a live system, with the disk mounted:
   `sudo recipe/seal --root /mnt/target`
4. `sudo recipe/image-check --root /mnt/target --manifest images/ID.json --site-names SITES.txt --deny-uuids UUIDS.txt --org-key ORG.pub`
5. Capture with Clonezilla only if the check says the disk may be captured.

## `seal`

Removes what no two boxes may share (SSH host keys, TLS keys and certificate,
power-bridge key, machine-id, DHCP leases, random seed, logs, journals,
histories, package lists), writes `settings.xml` and `network_map.xml` with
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
install; and a disk that is not ready for its first boot.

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

- That `image-check` raises no false alarm on a real install: it has only seen
  made-up trees.
- That the live system used for sealing has `python3`.

## Tests

`python3 -m pytest tests/`. They need no root and touch only temporary folders.

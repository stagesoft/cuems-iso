#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""preseed_vm - install Debian with the answer file in a virtual machine.

    python3 -B tests/vm/preseed_vm.py --iso DEBIAN-12-NETINST.iso --work NEW_DIR [--stick]

With --stick it makes the image of recipe/make-usb and boots the machine from it:
its boot menu, its answer file read from the stick. Without it, the installer's
kernel is started directly and the answer file comes over the network.

What no test of the text can show: what the installer really does with the
answers. It runs the real installer (UEFI, KVM, the network of the host) on an
empty sparse disk, then reads the disk image, without root: the partition table,
root's password field and the files the installer leaves.

A box keeps two things to a person that a test has to answer for itself: which
disk to use and the confirmations. They are added here, to the copy the virtual
machine gets, and nowhere else. The last notice is answered too, so that the
machine ends.

It does not show what depends on the box: its firmware, its disks beside the
USB stick, its network cards. It has ONE wired card, with its link up at once: a
late link, a second card or Wi-Fi are only seen on a box.

Needs qemu-system-x86, /dev/kvm, OVMF, bsdtar, sfdisk and debugfs. Not run by
pytest: it takes minutes and downloads from the Debian mirror.
"""

import argparse
import functools
import http.server
import importlib.machinery
import importlib.util
import json
import pathlib
import secrets
import shutil
import subprocess
import sys
import threading

REPO = pathlib.Path(__file__).resolve().parents[2]
OVMF = pathlib.Path('/usr/share/OVMF')
# The size of a 120 GB SATA disk, as one is sold.
DISK_BYTES = 120040980480
FOR_THE_VM_ONLY = """
d-i partman-auto/disk string /dev/vda
d-i partman-partitioning/confirm_write_new_label boolean true
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i finish-install/reboot_in_progress note
d-i netcfg/choose_interface select auto
"""


def recipe_tool(name):
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader(name.replace('-', '_'),
                                                  str(REPO / 'recipe' / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def run(argv, **kwargs):
    return subprocess.run(argv, check=True, text=True, **kwargs)


def inside(disk, start, command):
    """debugfs on the file system that begins at sector `start` of the image."""
    done = subprocess.run(['/sbin/debugfs', '-R', command, f'{disk}?offset={start * 512}'],
                          capture_output=True, text=True)
    return done.stdout


def password_kind(shadow):
    for line in shadow.splitlines():
        if line.startswith('root:'):
            field = line.split(':')[1]
            if not field:
                return 'EMPTY'
            if not field.lstrip('!*'):
                return f'locked ({field})'
            return 'a password hash'
    return 'no root line'


def examine(disk):
    table = json.loads(run(['/sbin/sfdisk', '--json', str(disk)],
                           capture_output=True).stdout)['partitiontable']
    parts = [{'number': i + 1, 'start': p['start'], 'MB': p['size'] * 512 // 10**6,
              'type': p['type']} for i, p in enumerate(table['partitions'])]
    found = {'label': table['label'], 'partitions': parts}
    if len(parts) >= 2:
        root = parts[1]['start']
        found['root password'] = password_kind(inside(disk, root, 'cat /etc/shadow'))
        found['build mark'] = inside(disk, root, 'cat /etc/cuems-build-box').strip()
        found['login screen'] = inside(disk, root,
                                       'cat /etc/issue.d/cuems-build-box.issue').strip()
        found['authorized keys'] = len(inside(disk, root,
                                              'cat /root/.ssh/authorized_keys').splitlines())
        found['swap in fstab'] = 'swap' in inside(disk, root, 'cat /etc/fstab').replace(
            '# swap', '')
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(prog='preseed_vm', description=__doc__.split('\n')[0])
    parser.add_argument('--iso', required=True)
    parser.add_argument('--work', required=True, help='a directory that does not exist yet')
    parser.add_argument('--root-size-mb', type=int, default=32000)
    parser.add_argument('--minutes', type=int, default=30)
    parser.add_argument('--stick', action='store_true',
                        help="boot from recipe/make-usb's image, through its menu")
    parser.add_argument('--xorriso', default='xorriso')
    args = parser.parse_args(argv)
    iso = pathlib.Path(args.iso).resolve()
    work = pathlib.Path(args.work).resolve()
    work.mkdir(parents=True)
    served, boot = work / 'served', work / 'boot'
    served.mkdir()
    boot.mkdir()

    # A key made for this run: nothing real goes into the machine.
    run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'vm@test', '-f', str(work / 'key')])
    serial = 'DEBIAN_FRONTEND=text console=ttyS0,115200n8'
    server = None
    stick = iso
    if args.stick:
        stick = work / 'cuems-install.iso'
        # For the machine only: it picks the first entry itself, and says it on
        # the serial line.
        token = recipe_tool('make-usb').make(
            iso, stick, (work / 'key.pub').read_text().strip(), args.root_size_mb,
            xorriso=args.xorriso, extra_answers=FOR_THE_VM_ONLY, extra_cmdline=serial,
            menu_prefix='set default=0\nset timeout=5\n')
        start_with = []
    else:
        token = secrets.token_hex(16)
        answers = recipe_tool('render-preseed').render((work / 'key.pub').read_text(),
                                                       args.root_size_mb, token)
        (served / 'preseed.cfg').write_text(answers + FOR_THE_VM_ONLY)
        run(['bsdtar', '-xf', str(iso), '-C', str(boot), 'install.amd/vmlinuz',
             'install.amd/initrd.gz'])
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
        # On the loopback only: the machine reaches it as 10.0.2.2.
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f'http://10.0.2.2:{server.server_address[1]}/preseed.cfg'
        start_with = ['-kernel', str(boot / 'install.amd/vmlinuz'),
                      '-initrd', str(boot / 'install.amd/initrd.gz'),
                      '-append', f'auto=true priority=critical url={url} {serial} '
                                 '--- console=ttyS0,115200n8']

    disk = work / 'disk.raw'
    with open(disk, 'wb') as f:
        f.truncate(DISK_BYTES)
    shutil.copyfile(OVMF / 'OVMF_VARS_4M.fd', work / 'vars.fd')
    command = [
        'qemu-system-x86_64', '-enable-kvm', '-m', '2048', '-smp', '4', '-nographic',
        '-no-reboot',
        '-drive', f'if=pflash,format=raw,readonly=on,file={OVMF / "OVMF_CODE_4M.fd"}',
        '-drive', f'if=pflash,format=raw,file={work / "vars.fd"}',
        '-drive', f'if=virtio,format=raw,file={disk}',
        # The ISO as a USB stick, as at a box: a second disk beside the one to fill.
        '-device', 'qemu-xhci',
        '-drive', f'if=none,id=stick,format=raw,readonly=on,file={stick}',
        '-device', 'usb-storage,drive=stick,removable=on' + (',bootindex=0' if args.stick else ''),
        '-netdev', 'user,id=net0', '-device', 'virtio-net-pci,netdev=net0', *start_with]
    with open(work / 'console.log', 'wb') as log:
        try:
            subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                           timeout=args.minutes * 60)
        except subprocess.TimeoutExpired:
            print(f'preseed_vm: not finished after {args.minutes} minutes: see '
                  f'{work / "console.log"}', file=sys.stderr)
            return 1
        finally:
            if server:
                server.shutdown()
    try:
        found = examine(disk)
    except (subprocess.CalledProcessError, KeyError, ValueError) as e:
        print(f'preseed_vm: the disk cannot be read ({e}): see {work / "console.log"}',
              file=sys.stderr)
        return 1
    found['build mark is the token'] = found.pop('build mark', '') == token
    found['started from'] = 'the stick of make-usb' if args.stick else 'the installer kernel'
    print(json.dumps(found, indent=2))
    wrong = verdict(found, args.root_size_mb)
    for why in wrong:
        print(f'preseed_vm: WRONG: {why}', file=sys.stderr)
    return 1 if wrong else 0


def verdict(found, root_size_mb):
    wrong = []
    parts = found['partitions']
    if len(parts) != 2:
        wrong.append(f'{len(parts)} partitions: the EFI one and the root, and no other')
    elif abs(parts[1]['MB'] - root_size_mb) > 100:
        wrong.append(f'the root is {parts[1]["MB"]} MB, not {root_size_mb}')
    if not str(found.get('root password', '')).startswith('locked'):
        wrong.append('root has a password')
    if found.get('swap in fstab'):
        wrong.append('swap')
    if not found.get('build mark is the token'):
        wrong.append('the build mark is not there')
    if found.get('authorized keys') != 1:
        wrong.append('not exactly one authorized key')
    return wrong


if __name__ == '__main__':
    sys.exit(main())

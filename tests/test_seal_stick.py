# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""The Clonezilla stick that seals: what it adds, and what seal-box does.

On made-up disks and a made-up stick. That Clonezilla starts the entry and that
the real disk is sealed are seen on a box.
"""

import importlib.machinery
import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def load(name, rel):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / rel))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


maker = load('make_seal_stick', 'recipe/make-seal-stick')
sb = load('seal_box', 'recipe/live/seal-box')

MENU = '''set default="0"
set timeout="30"
menuentry "Clonezilla live (VGA 800x600)" --id live-default {
  search --set -f /live/vmlinuz
  $linux_cmd /live/vmlinuz boot=live username=user config quiet locales= keyboard-layouts= ocs_live_run="ocs-live-general" ocs_live_extra_param="" ocs_live_batch="no" vga=788 net.ifnames=0
  $initrd_cmd /live/initrd.img
}
menuentry --hotkey=r "Clonezilla live (To RAM)" --id live-toram {
  search --set -f /live/vmlinuz
}
'''


# --- the stick ------------------------------------------------------------------

def entry_of(menu, ident):
    start = menu.index(f'--id {ident} ')
    start = menu.rfind('menuentry', 0, start)
    return menu[start:menu.index('\n}', start)]


def test_our_entry_comes_after_the_default_which_stays_the_default():
    menu = maker.with_entry(MENU)
    assert menu.index('--id live-default') < menu.index('--id cuems-seal') < menu.index('--id live-toram')
    assert entry_of(menu, 'live-default') == entry_of(MENU, 'live-default')
    assert 'set default="0"' in menu


def test_our_entry_boots_like_the_default_and_asks_nothing():
    entry = entry_of(maker.with_entry(MENU), 'cuems-seal')
    for word in ('boot=live', 'vga=788', 'net.ifnames=0', '$initrd_cmd /live/initrd.img',
                 'locales=en_US.UTF-8', 'keyboard-layouts=es',
                 'ocs_live_run="python3 -B /run/live/medium/cuems/recipe/live/seal-box"'):
        assert word in entry, word


def test_adding_it_again_does_not_add_it_twice():
    once = maker.with_entry(MENU)
    assert maker.with_entry(once) == once


@pytest.mark.parametrize('menu', ['set x=1\n', MENU.replace('keyboard-layouts= ', '')])
def test_a_menu_it_does_not_know_is_refused(menu):
    with pytest.raises(maker.Refused):
        maker.with_entry(menu)


def clonezilla(tmp_path):
    stick = tmp_path / 'stick'
    (stick / 'boot/grub').mkdir(parents=True)
    (stick / 'live').mkdir()
    (stick / 'boot/grub/grub.cfg').write_text(MENU)
    (stick / 'live/filesystem.squashfs').write_text('x')
    (stick / 'Clonezilla-Live-Version').write_text('clonezilla-live-3.1.2-9-amd64\n')
    (stick / 'my-own-script.sh').write_text('mine\n')
    lists = tmp_path / 'lists'
    lists.mkdir()
    for name in maker.LISTS:
        (lists / name).write_text('something\n')
    manifest = tmp_path / 'm.json'
    manifest.write_text('{"id": "x"}')
    return stick, manifest, lists


def test_it_adds_the_tools_and_leaves_the_rest(tmp_path):
    stick, manifest, lists = clonezilla(tmp_path)
    maker.make(stick, manifest, lists, 'abc123')
    for rel in ('cuems/recipe/seal', 'cuems/recipe/image-check', 'cuems/recipe/lock',
                'cuems/recipe/live/seal-box', 'cuems/recipe/lib/imagetree.py',
                'cuems/recipe/templates/settings.xml', 'cuems/check/uuids.txt', 'cuems/manifest.json'):
        assert (stick / rel).is_file(), rel
    assert (stick / 'cuems/VERSION').read_text() == 'abc123\n'
    assert (stick / 'my-own-script.sh').read_text() == 'mine\n'
    assert (stick / 'boot/grub/grub.cfg.cuems-orig').read_text() == MENU
    assert not list(stick.rglob('__pycache__'))
    maker.make(stick, manifest, lists, 'def456')
    assert (stick / 'boot/grub/grub.cfg.cuems-orig').read_text() == MENU


@pytest.mark.parametrize('break_it', [
    lambda stick, lists: (stick / 'Clonezilla-Live-Version').unlink(),
    lambda stick, lists: (lists / 'uuids.txt').write_text('\n'),
    lambda stick, lists: (stick / 'boot/grub/grub.cfg').write_text('other\n'),
])
def test_a_refusal_changes_nothing(tmp_path, break_it):
    stick, manifest, lists = clonezilla(tmp_path)
    break_it(stick, lists)
    before = sorted(str(p) for p in stick.rglob('*'))
    with pytest.raises(maker.Refused):
        maker.make(stick, manifest, lists, 'abc')
    assert sorted(str(p) for p in stick.rglob('*')) == before


# --- seal-box ---------------------------------------------------------------------

EFI = sb.EFI_TYPE


def part(name, fstype, parttype=''):
    return {'name': name, 'path': f'/dev/{name}', 'type': 'part', 'fstype': fstype,
            'parttype': parttype, 'rm': False, 'size': '1G', 'model': None}


def disk(name, children, rm=False):
    return {'name': name, 'path': f'/dev/{name}', 'type': 'disk', 'fstype': None, 'rm': rm,
            'size': '111.8G', 'model': 'WDC', 'children': children}


class Machine:
    def __init__(self, tmp_path, answers=('SELLAR', 'n'), disks=None, marked=('/dev/sda2',)):
        self.stick = tmp_path / 'stick'
        (self.stick / 'cuems/check').mkdir(parents=True)
        (self.stick / 'cuems/check/uuids.txt').write_text('u\n')
        (self.stick / 'cuems/manifest.json').write_text('{"id": "base-test"}')
        self.disks = disks if disks is not None else [
            disk('sda', [part('sda1', 'vfat', EFI), part('sda2', 'ext4')]),
            disk('sdb', [part('sdb1', 'vfat'), part('sdb2', 'ext4')], rm=True)]
        self.marked, self.answers, self.calls, self.said = set(marked), list(answers), [], []
        self.fail = None
        self.check = 0
        self.stuck = None
        self.box = sb.Box(self.stick, tmp_path / 'mnt/target', run=self.run,
                          ask=self.ask, say=self.said.append)

    def ask(self, question):
        self.said.append(question)
        return self.answers.pop(0)

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        out, code = '', 0
        if argv[0] == 'lsblk':
            out = json.dumps({'blockdevices': self.disks})
        elif argv[:3] == ['mount', '-o', 'ro,noload']:
            probe = pathlib.Path(argv[-1])
            mark = probe / 'etc/cuems/image-release'
            mark.parent.mkdir(parents=True, exist_ok=True)
            if argv[-2] in self.marked:
                mark.write_text('IMAGE_ID=base-test\nTRIAL=yes\n')
            else:
                mark.unlink(missing_ok=True)
        elif argv[0] == 'efibootmgr' and len(argv) == 1:
            out = 'BootOrder: 0001,0002\nBoot0001* debian\nBoot0002* UEFI: stick\n'
        elif argv[0] == sys.executable:
            name = pathlib.Path(argv[2]).name
            code = 1 if name == self.fail else (self.check if name == 'image-check' else 0)
            out = {'lock': '{"cuems-common": "1"}',
                   'image-check': f'image-check: {"2 failures" if self.check else "may be captured"}\n'}.get(name, '')
        elif argv[0] == 'umount' and self.stuck and argv[-1].endswith(self.stuck):
            code = 32
        return subprocess.CompletedProcess(argv, code, out, 'boom' if code else '')

    def tools(self):
        return [pathlib.Path(c[2]).name for c in self.calls if c[0] == sys.executable]

    def commands(self):
        return [' '.join(c) for c in self.calls]


def test_it_seals_the_installed_disk_and_leaves_it_unmounted(tmp_path):
    m = Machine(tmp_path)
    assert sb.run(m.box) == 0
    assert m.tools() == ['lock', 'seal', 'image-check']
    text = m.commands()
    seal_at = next(i for i, c in enumerate(text) if '/recipe/seal ' in c)
    logs_at = next(i for i, c in enumerate(text) if c.startswith('tar '))
    assert logs_at < seal_at, 'the logs are saved before the seal removes them'
    assert any(c.startswith('umount') and c.endswith('target') for c in text[seal_at:])
    report = next((m.stick / 'cuems/reports').iterdir())
    assert 'may be captured' in (report / 'image-check.txt').read_text()
    assert json.loads((report / 'packages.json').read_text()) == {'cuems-common': '1'}
    assert any('may be captured' in line for line in m.said)


@pytest.mark.parametrize('answer', ['', 'sellar', 'si', 'SELLAR '.lower()])
def test_nothing_is_changed_without_the_word(tmp_path, answer):
    m = Machine(tmp_path, answers=(answer,))
    with pytest.raises(sb.Stop, match='no se ha modificado nada'):
        sb.run(m.box)
    assert m.tools() == [] and not (m.stick / 'cuems/reports').exists()
    assert all('ro,noload' in c or not c.startswith('mount') for c in m.commands())


def test_a_removable_disk_is_never_looked_at(tmp_path):
    m = Machine(tmp_path, marked=('/dev/sdb2',))
    with pytest.raises(sb.Stop, match='ningún disco'):
        sb.run(m.box)
    assert not any('/dev/sdb' in c for c in m.commands())


def test_two_installed_systems_are_not_chosen_between(tmp_path):
    disks = [disk('sda', [part('sda1', 'vfat', EFI), part('sda2', 'ext4')]),
             disk('sdc', [part('sdc1', 'vfat', EFI), part('sdc2', 'ext4')])]
    m = Machine(tmp_path, disks=disks, marked=('/dev/sda2', '/dev/sdc2'))
    with pytest.raises(sb.Stop, match='más de un'):
        sb.run(m.box)


def test_a_failed_seal_says_so_and_unmounts(tmp_path):
    m = Machine(tmp_path)
    m.fail = 'seal'
    with pytest.raises(sb.Stop, match='sellado ha fallado'):
        sb.run(m.box)
    assert 'image-check' not in m.tools()
    assert [c for c in m.commands() if c.startswith('umount')][-1].endswith('target')


@pytest.mark.parametrize('answer, deleted', [('s', True), ('n', False), ('', False)])
def test_the_boot_entry_goes_only_when_asked_for(tmp_path, answer, deleted):
    m = Machine(tmp_path, answers=('SELLAR', answer))
    sb.run(m.box)
    assert ('efibootmgr -q -b 0001 -B' in m.commands()) is deleted


def test_started_from_the_stick_it_finds_the_sticks_root():
    """The tools are at <stick>/cuems/recipe/live/seal-box, as the menu names it."""
    program = pathlib.Path(maker.LIVE_PROGRAM)
    assert sb.stick_root(program) == pathlib.Path('/run/live/medium')


# --- second round: what the review found ------------------------------------------

@pytest.mark.parametrize('result', [1, 3])
def test_a_disk_the_gate_does_not_pass_is_not_reported_as_good(tmp_path, result):
    m = Machine(tmp_path)
    m.check = result
    assert sb.run(m.box) == sb.NOT_PASSED
    said = '\n'.join(m.said)
    assert 'NO capturar' in said and '2 failures' in said


@pytest.mark.parametrize('code, typed, off', [
    (0, '', True), (0, 'consola', False),
    # After a gate that did not pass, a bare Enter must not lose the screen.
    (3, '', False), (3, 'apagar', True), (1, '', False), (1, 'apagar', False)])
def test_when_it_powers_off(tmp_path, code, typed, off):
    m = Machine(tmp_path, answers=(typed,))
    sb.finish(m.box, code)
    assert (['poweroff'] in m.calls) is off


def test_the_manifest_is_checked_as_it_is(tmp_path):
    """Filling its package list from this disk would compare the disk with itself."""
    m = Machine(tmp_path)
    (m.stick / 'cuems/manifest.json').write_text(
        '{"id": "base-test", "packages": {"cuems-common": "0"}}')
    sb.run(m.box)
    report = next((m.stick / 'cuems/reports').iterdir())
    assert json.loads((report / 'manifest.json').read_text())['packages'] == {'cuems-common': '0'}


@pytest.mark.parametrize('how', [{'rm': True}, {'tran': 'usb'}])
def test_a_disk_on_usb_is_never_the_one(tmp_path, how):
    """A USB enclosure or dock often says it is not removable."""
    usb = dict(disk('sdc', [part('sdc1', 'vfat', EFI), part('sdc2', 'ext4')]), **how)
    m = Machine(tmp_path, disks=[usb], marked=('/dev/sdc2',))
    with pytest.raises(sb.Stop, match='ningún disco'):
        sb.run(m.box)
    assert 'TRAN' in ' '.join(m.commands())


def test_another_images_disk_is_refused_before_anything(tmp_path):
    m = Machine(tmp_path)
    (m.stick / 'cuems/manifest.json').write_text('{"id": "base-other"}')
    with pytest.raises(sb.Stop, match='base-other'):
        sb.run(m.box)
    assert m.tools() == [] and not (m.stick / 'cuems/reports').exists()


@pytest.mark.parametrize('point', ['boot/efi', 'target'])
def test_a_disk_that_stays_mounted_is_said(tmp_path, point):
    m = Machine(tmp_path)
    m.stuck = point
    with pytest.raises(sb.Stop, match='sigue montado'):
        sb.run(m.box)
    assert not any('desmontado.' in line for line in m.said)

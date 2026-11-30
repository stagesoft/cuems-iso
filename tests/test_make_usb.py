# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""make-usb - the installer stick with the answers on it.

These prove what it refuses and what it puts into the image. That a machine
boots the stick and installs is the virtual machine's job (tests/vm).
"""

import hashlib
import importlib.machinery
import importlib.util
import pathlib
import re
import stat

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def load(name, rel):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / rel))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


usb = load('make_usb', 'recipe/make-usb')

ORG_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexampleOrgKeyOnly org@example'
GRUB = """set theme=/boot/grub/theme/1
menuentry --hotkey=g 'Graphical install' {
    linux    /install.amd/vmlinuz vga=788 --- quiet
    initrd   /install.amd/gtk/initrd.gz
}
menuentry --hotkey=i 'Install' {
    linux    /install.amd/vmlinuz vga=788 --- quiet
    initrd   /install.amd/initrd.gz
}
"""


# --- the official image ------------------------------------------------------------

def official(tmp_path, content=b'iso bytes'):
    iso = tmp_path / 'debian-12-amd64-netinst.iso'
    iso.write_bytes(content)
    sums = tmp_path / 'SHA256SUMS'
    sums.write_text(f'{hashlib.sha256(content).hexdigest()}  {iso.name}\n'
                    f'{"0" * 64}  another.iso\n')
    return iso, sums


def test_the_official_image_is_taken_only_with_its_checksum(tmp_path):
    iso, sums = official(tmp_path)
    usb.check_iso(iso, sums)
    iso.write_bytes(b'changed')
    with pytest.raises(usb.Refused, match='checksum'):
        usb.check_iso(iso, sums)


def test_an_image_the_list_does_not_name_is_refused(tmp_path):
    iso, sums = official(tmp_path)
    renamed = iso.rename(tmp_path / 'other-name.iso')
    with pytest.raises(usb.Refused, match='not in'):
        usb.check_iso(renamed, sums)


# --- the menu ------------------------------------------------------------------------

def first_entry(text):
    start = text.index('menuentry')
    return text[start:text.index('}', start)]


def test_ours_is_the_first_entry_and_the_others_stay(tmp_path):
    text = usb.with_entry(GRUB)
    assert 'Instalar CUEMS' in first_entry(text)
    assert text.count('menuentry') == 3 and "'Install'" in text


def test_the_entry_needs_nothing_typed(tmp_path):
    entry = first_entry(usb.with_entry(GRUB))
    for word in ('preseed/file=/cdrom/cuems/preseed.cfg', 'locale=en_US.UTF-8', 'keymap=es'):
        assert word in entry, word
    # No lower priority and no "auto": the installer still asks which disk.
    assert 'priority=' not in entry and 'auto=true' not in entry
    assert entry.index('preseed/file') < entry.index(' --- ')


def test_the_menu_waits_for_a_person(tmp_path):
    """A stick left in a box must not start an installer by itself."""
    assert 'timeout' not in usb.with_entry(GRUB)


def test_a_menu_that_is_not_the_installers_is_refused():
    with pytest.raises(usb.Refused):
        usb.with_entry('set theme=x\n')


def test_the_images_own_check_list_follows_the_changed_files():
    listing = 'a' * 32 + '  ./boot/grub/grub.cfg\n' + 'b' * 32 + '  ./install.amd/vmlinuz\n'
    out = usb.with_checksums(listing, {'./boot/grub/grub.cfg': b'new menu',
                                       './cuems/preseed.cfg': b'answers'})
    assert f'{hashlib.md5(b"new menu").hexdigest()}  ./boot/grub/grub.cfg' in out
    assert f'{hashlib.md5(b"answers").hexdigest()}  ./cuems/preseed.cfg' in out
    assert 'b' * 32 + '  ./install.amd/vmlinuz' in out


# --- making it -------------------------------------------------------------------------

class Tools:
    """bsdtar and xorriso, as far as make-usb asks them."""

    def __init__(self, fail=False, partial=False, interrupt=False):
        self.calls, self.fail, self.mapped = [], fail, {}
        self.partial, self.interrupt = partial, interrupt

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[0] == 'bsdtar':
            return usb.subprocess.CompletedProcess(argv, 0, {'boot/grub/grub.cfg': GRUB.encode(),
                                                             'md5sum.txt': b''}[argv[-1]], b'')
        if self.partial or self.interrupt:
            pathlib.Path(argv[argv.index('-outdev') + 1]).write_bytes(b'half an image')
        if self.interrupt:
            raise KeyboardInterrupt
        if self.fail:
            return usb.subprocess.CompletedProcess(argv, 1, b'', b'boom')
        for i, word in enumerate(argv):
            if word == '-map':
                self.mapped[argv[i + 2]] = pathlib.Path(argv[i + 1]).read_text()
        pathlib.Path(argv[argv.index('-outdev') + 1]).write_bytes(b'new image')
        return usb.subprocess.CompletedProcess(argv, 0, b'', b'')


def make(tmp_path, tools, **kwargs):
    iso, _ = official(tmp_path)
    out = tmp_path / 'cuems-install.iso'
    token = usb.make(iso, out, ORG_KEY, 32000, run=tools, **kwargs)
    return out, token


def test_the_answers_and_the_build_token_go_into_the_image(tmp_path):
    tools = Tools()
    out, token = make(tmp_path, tools)
    answers = tools.mapped['/cuems/preseed.cfg']
    assert token in answers and ORG_KEY in answers and '@@' not in answers
    assert 'Instalar CUEMS' in tools.mapped['/boot/grub/grub.cfg']
    assert './cuems/preseed.cfg' in tools.mapped['/md5sum.txt']
    command = tools.calls[-1]
    assert command[command.index('-boot_image') + 1:command.index('-boot_image') + 3] == ['any', 'replay']


def test_the_image_and_its_token_are_private(tmp_path):
    """The token is what tells the recipe it is on its own build box."""
    out, token = make(tmp_path, Tools())
    kept = pathlib.Path(f'{out}.token')
    assert kept.read_text().strip() == token
    for path in (out, kept):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path


def test_every_stick_gets_its_own_token(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    assert make(tmp_path / 'a', Tools())[1] != make(tmp_path / 'b', Tools())[1]


def test_an_image_that_is_there_is_not_written_over(tmp_path):
    (tmp_path / 'cuems-install.iso').write_bytes(b'someone else')
    with pytest.raises(usb.Refused, match='exists'):
        make(tmp_path, Tools())
    assert (tmp_path / 'cuems-install.iso').read_bytes() == b'someone else'


def test_the_image_is_not_made_inside_the_repository(tmp_path):
    iso, _ = official(tmp_path)
    with pytest.raises(usb.Refused, match='repository'):
        usb.make(iso, REPO / 'images/x.iso', ORG_KEY, 32000, run=Tools())


def test_a_failure_leaves_no_half_made_image_and_no_token(tmp_path):
    with pytest.raises(usb.Failed):
        make(tmp_path, Tools(fail=True))
    assert not (tmp_path / 'cuems-install.iso').exists()
    assert not (tmp_path / 'cuems-install.iso.token').exists()


def left_behind(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name.startswith('cuems-install'))


def test_a_half_written_image_does_not_stay(tmp_path):
    """It holds the token."""
    with pytest.raises(usb.Failed):
        make(tmp_path, Tools(fail=True, partial=True))
    assert left_behind(tmp_path) == []


def test_an_interrupted_run_leaves_nothing(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        make(tmp_path, Tools(interrupt=True))
    assert left_behind(tmp_path) == []


def test_a_token_that_cannot_be_written_leaves_no_image(tmp_path, monkeypatch):
    def refuse(path, text):
        raise OSError('disk full')
    monkeypatch.setattr(usb, 'write_token', refuse)
    with pytest.raises(OSError):
        make(tmp_path, Tools())
    assert left_behind(tmp_path) == []


def test_nothing_but_the_image_and_its_token_stays(tmp_path):
    make(tmp_path, Tools())
    assert left_behind(tmp_path) == ['cuems-install.iso', 'cuems-install.iso.token']


# --- the command ---------------------------------------------------------------------

def arguments(tmp_path, *extra):
    iso, sums = official(tmp_path)
    key = tmp_path / 'org.pub'
    key.write_text(ORG_KEY + '\n')
    return ['--iso', str(iso), '--sha256sums', str(sums), '--org-key', str(key),
            '--root-size-mb', '32000', '--out', str(tmp_path / 'cuems-install.iso'), *extra]


def test_without_debians_signature_it_refuses(tmp_path, capsys, monkeypatch):
    """A checksum list from where the image came proves nothing about who made it."""
    monkeypatch.setattr(usb.shutil, 'which', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(usb, 'make', lambda *a, **k: pytest.fail('made without a signature'))
    assert usb.main(arguments(tmp_path)) == 2
    assert '--signature' in capsys.readouterr().err


def test_going_without_the_signature_has_to_be_said(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(usb.shutil, 'which', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(usb, 'make', lambda *a, **k: 'a1' * 16)
    assert usb.main(arguments(tmp_path, '--insecure-no-signature')) == 0
    assert 'not checked' in capsys.readouterr().err


@pytest.mark.parametrize('missing', ['xorriso', 'bsdtar'])
def test_a_missing_tool_is_named(tmp_path, capsys, monkeypatch, missing):
    monkeypatch.setattr(usb.shutil, 'which',
                        lambda name: None if name == missing else f'/usr/bin/{name}')
    assert usb.main(arguments(tmp_path, '--insecure-no-signature')) == 2
    assert missing in capsys.readouterr().err


def test_the_entrys_key_is_not_one_the_menu_keeps_for_itself():
    """GRUB takes c (command line) and e (edit) before any entry's key."""
    key = re.search(r"--hotkey=(\S) 'Instalar CUEMS", usb.with_entry(GRUB)).group(1)
    assert key not in 'ce' and f'--hotkey={key} ' not in GRUB

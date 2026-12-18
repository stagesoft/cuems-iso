# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""The install: manifest, the workstation side, the box side, the preseed.

They prove what is refused and which commands run in which order. That a box
installs and boots is AC1, on a rig.
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def load(name, rel):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / rel))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


install = load('install_tool', 'recipe/install')
onbox = load('on_box', 'recipe/on-box')
preseed = load('render_preseed', 'recipe/render-preseed')
lock = load('lock_tool', 'recipe/lock')
mf = install.manifest

ORG_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexampleOrgKeyOnly org@example'
TOKEN = 'a1' * 16


def package(tmp_path, name, source='released', content=None):
    data = (content or name).encode()
    path = tmp_path / f'{name}_1_all.deb'
    path.write_bytes(data)
    return {'package': name, 'version': '1', 'file': path.name,
            'sha256': hashlib.sha256(data).hexdigest(), 'from': source}


def bundle(tmp_path, content='companion'):
    path = tmp_path / 'companion-installer-1+x.tar.gz'
    path.write_bytes(content.encode())
    return {'version': '1+x', 'file': path.name,
            'sha256': hashlib.sha256(content.encode()).hexdigest(), 'tree_sha256': 'c' * 64}


def manifest_for(tmp_path, **changes):
    data = {'id': 'base-bookworm-20260101.1', 'debian': ['openssh-server'], 'snapshot': '20260101T000000Z',
            'kernel': 'linux-image-6.1.0-1-amd64', 'debconf': ['a b/c boolean true'], 'gaps': [],
            'generated': [], 'packages': {},
            'local': [package(tmp_path, n) for n in ('cuems-utils', 'cuems-common')],
            'companion': bundle(tmp_path)}
    data.update(changes)
    return data


# --- the manifest -----------------------------------------------------------------

def test_the_shipped_manifest_is_well_formed_and_declares_what_is_missing():
    data = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    mf.validate(data)
    assert data['gaps'], 'a trial manifest with no gap would be taken for a real one'
    names = {e['package'] for e in data['local']}
    assert 'cuems-midiconnector' not in names and 'xjadeo' not in names
    for need in ('cloud-guest-utils', 'gdisk', 'isc-dhcp-client', 'openssh-server', 'python3'):
        assert need in data['debian']


def test_the_shipped_manifest_cannot_make_an_image_to_capture():
    data = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    reasons = mf.not_capturable(data)
    # Every package is released since cuems-common 1.3.0-33, the kernel is chosen (D3:
    # -50 for FormitGo 1.0, 2026-12-17) and so is the snapshot (20261201, 2026-12-17); the
    # gaps still open stop it.
    assert any('generated' in r for r in reasons)
    assert not any('snapshot' in r for r in reasons)
    assert not any('kernel' in r for r in reasons)
    assert mf.kernel_package(data) == 'linux-image-6.1.0-50-amd64'


@pytest.mark.parametrize('changes, word', [
    ({'gaps': [{'id': 'x', 'what': 'y'}]}, 'gap'),
    ({'kernel': None}, 'kernel'), ({'snapshot': None}, 'snapshot')])
def test_anything_missing_stops_a_capture_install(tmp_path, changes, word):
    assert any(word in r for r in mf.not_capturable(manifest_for(tmp_path, **changes)))


def test_a_package_that_is_not_released_stops_a_capture_install(tmp_path):
    data = manifest_for(tmp_path)
    data['local'][0]['from'] = 'testing'
    assert any('cuems-utils' in r and 'testing' in r for r in mf.not_capturable(data))


def test_the_companion_exception_is_not_needed_for_packages(tmp_path):
    assert mf.not_capturable(manifest_for(tmp_path)) == []


def test_an_image_without_companion_may_be_captured(tmp_path):
    """Companion and the power bridge are installed per site (Ion 2026-12-17)."""
    assert mf.not_capturable(manifest_for(tmp_path, companion=None)) == []


@pytest.mark.parametrize('changes', [
    {'id': ''}, {'id': 'a b'}, {'debian': 'x'}, {'debian': ['a; rm -rf x']},
    {'debconf': ['one\ntwo b c']}, {'kernel': 'x$(y)'}, {'snapshot': 'yesterday'},
    {'local': [{'package': 'a', 'file': '../a.deb', 'sha256': '0' * 64, 'version': '1',
                'from': 'released'}]},
    {'local': [{'package': 'a', 'file': 'a.deb', 'sha256': 'short', 'version': '1',
                'from': 'released'}]},
    {'local': [{'package': 'a', 'file': 'a.deb', 'sha256': '0' * 64, 'version': '1',
                'from': 'somewhere'}]},
    {'companion': 'x'}, {'companion': {'version': '1'}},
    {'companion': {'version': '1', 'file': '../c.tar.gz', 'sha256': '0' * 64,
                   'tree_sha256': '0' * 64}},
    {'companion': {'version': '1', 'file': 'c.tar.gz', 'sha256': '0' * 64,
                   'tree_sha256': 'short'}}])
def test_a_manifest_that_could_do_harm_or_means_nothing_is_refused(tmp_path, changes):
    """Its words end up in commands run as root on the box."""
    with pytest.raises(ValueError):
        mf.validate(manifest_for(tmp_path, **changes))


# --- the workstation side ---------------------------------------------------------------

def test_every_package_file_is_found_and_matches_its_checksum(tmp_path):
    data = manifest_for(tmp_path)
    found = install.find_packages(data, [tmp_path])
    assert [p.name for p in found] == [e['file'] for e in data['local']]


def test_a_changed_package_file_is_refused(tmp_path):
    data = manifest_for(tmp_path)
    (tmp_path / data['local'][0]['file']).write_bytes(b'something else')
    with pytest.raises(install.Refused, match='checksum'):
        install.find_packages(data, [tmp_path])


def test_a_missing_package_file_is_refused(tmp_path):
    data = manifest_for(tmp_path)
    (tmp_path / data['local'][1]['file']).unlink()
    with pytest.raises(install.Refused, match='not found'):
        install.find_packages(data, [tmp_path])


def test_the_companion_bundle_is_found_and_matches_its_checksum(tmp_path):
    data = manifest_for(tmp_path)
    assert install.find_companion(data, [tmp_path]).name == data['companion']['file']
    assert install.find_companion(dict(data, companion=None), [tmp_path]) is None
    (tmp_path / data['companion']['file']).write_bytes(b'another')
    with pytest.raises(install.Refused, match='checksum'):
        install.find_companion(data, [tmp_path])
    (tmp_path / data['companion']['file']).unlink()
    with pytest.raises(install.Refused, match='not found'):
        install.find_companion(data, [tmp_path])


def test_a_trial_without_companion_copies_none(tmp_path):
    commands = plan(tmp_path, trial=True, companion=None)
    assert [c[0] for c in commands] == ['ssh', 'scp', 'scp', 'ssh']


@pytest.mark.parametrize('host', ['localhost', 'root@localhost', '127.0.0.1', 'root@::1', '',
                                  '-oProxyCommand=x', 'root@a b'])
def test_the_install_never_aims_at_this_machine_or_at_nonsense(host):
    with pytest.raises(install.Refused):
        install.check_target(host, own_names={'myself'})


def test_nor_at_this_machine_by_its_name():
    with pytest.raises(install.Refused, match='this machine'):
        install.check_target('root@myself', own_names={'myself'})


@pytest.fixture
def tmp_path(tmp_path):
    """Released packages are the ones that come from a directory of that name."""
    released = tmp_path / 'rc1_packages'
    released.mkdir()
    return released


def plan(tmp_path, trial=False, **changes):
    data = manifest_for(tmp_path, **changes)
    path = tmp_path / 'm.json'
    path.write_text(json.dumps(data))
    return install.plan('root@box.test', path, [tmp_path], trial=trial, commit='abc1234',
                        token=TOKEN, check_repo=lambda path: None)


def test_a_capture_install_with_gaps_is_refused_before_anything_is_copied(tmp_path):
    with pytest.raises(install.Refused, match='--trial'):
        plan(tmp_path, gaps=[{'id': 'x', 'what': 'y'}])


def test_the_commands_copy_then_run_once_on_one_connection(tmp_path):
    commands = plan(tmp_path)
    assert [c[0] for c in commands] == ['ssh', 'scp', 'scp', 'scp', 'ssh']
    # They travel under fixed names: their own never reach a shell.
    assert commands[2][-1] == 'root@box.test:/root/recipe/manifest.json'
    assert commands[3][-1] == 'root@box.test:/root/recipe/companion.tar.gz'
    run = commands[-1][-1]
    assert 'systemd-run' in run and '--wait' in run and '/root/recipe/on-box' in run
    assert 'cat /root/recipe/install.log' in run and '--trial' not in run
    assert '--collect' in run and 'StandardOutput=truncate:' in run
    # One descriptor for both: two on the same file overwrite each other.
    assert 'StandardError=inherit' in run and 'StandardError=append' not in run
    assert f'--box-token {TOKEN}' in run
    for command in commands:
        assert 'StrictHostKeyChecking=no' not in ' '.join(command)


def test_a_trial_install_says_so_to_the_box(tmp_path):
    assert '--trial' in plan(tmp_path, trial=True)[-1][-1]


def test_a_dry_run_runs_nothing(tmp_path, capsys, monkeypatch):
    data = manifest_for(tmp_path)
    path = tmp_path / 'm.json'
    path.write_text(json.dumps(data))
    # Reading the recipe's commit is the one thing it may run.
    monkeypatch.setattr(install, 'recipe_commit', lambda: 'abc1234')
    monkeypatch.setattr(install.subprocess, 'run', lambda *a, **k: pytest.fail('ran'))
    monkeypatch.setattr(install, 'check_clean_recipe', lambda path: None)
    assert install.main(['--host', 'root@box.test', '--manifest', str(path), '--debs',
                         str(tmp_path), '--box-token', TOKEN, '--dry-run']) == 0
    assert 'systemd-run' in capsys.readouterr().out


# --- the box side ------------------------------------------------------------------------

BOOT_SCREEN_CFG = 'etc/default/grub.d/cuems-boot-screen.cfg'


class Box:
    def __init__(self, root, manifest):
        self.root = pathlib.Path(root)
        self.commands = []
        self.installed = False
        self.fail = None
        self.theme_in_packages = True
        self.grub_picture = True
        self.grub_helper = True
        self.write('etc/debian_version', '12.9\n')
        # What the installer leaves: its kernel and the metapackage. A purge takes them away
        # unless keep_kernels says the removal fails.
        self.kernels = ['linux-image-6.1.0-50-amd64', 'linux-image-amd64']
        self.keep_kernels = False
        self.kernels_unreadable = False
        self.write('etc/cuems-build-box', TOKEN + '\n')
        stage = self.root / 'root/recipe'
        (stage / 'debs').mkdir(parents=True)
        (stage / 'templates').mkdir()
        for e in manifest['local']:
            (stage / 'debs' / e['file']).write_bytes(b'x')
        if manifest.get('companion'):
            (stage / 'companion.tar.gz').write_bytes(b'x')
        for name in ('settings.xml', 'network_map.xml'):
            shutil.copy(REPO / 'recipe/templates' / name, stage / 'templates' / name)
        self.write('etc/cuems/net-mode.conf', 'NET_MODE=auto\nAP_ARMED=yes\n')
        (self.root / 'opt/cuems_library/projects').mkdir(parents=True)
        self.disk(('sda1', 1, 2048), ('sda2', 2, 1050624))

    def disk(self, *partitions):
        shutil.rmtree(self.root / 'sys', ignore_errors=True)
        for name, number, start in partitions:
            self.write(f'sys/class/block/sda/{name}/partition', f'{number}\n')
            self.write(f'sys/class/block/sda/{name}/start', f'{start}\n')

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def read(self, rel):
        return (self.root / rel).read_text()

    def exists(self, rel):
        return (self.root / rel).exists()

    def run(self, argv, **kwargs):
        self.commands.append(list(argv))
        line = ' '.join(argv)
        if self.fail and self.fail in line:
            return subprocess.CompletedProcess(argv, 1, '', 'boom')
        if argv[0] == 'dpkg-query' and argv[-1] == 'linux-image-*' and self.kernels_unreadable:
            return subprocess.CompletedProcess(argv, 2, '', 'dpkg: database locked')
        if argv[0] == 'dpkg-query' and argv[-1] == 'linux-image-*':
            return subprocess.CompletedProcess(
                argv, 0, ''.join(f'{k} install ok installed\n' for k in self.kernels)
                + 'linux-image-6.1.0-50-amd64-unsigned unknown ok not-installed\n', '')
        if argv[0] == 'apt-get' and 'download' in argv:
            name, version = argv[-1].split('=')
            pathlib.Path(kwargs['cwd'], f'{name}_{version}_amd64.deb').write_text('deb')
        if argv[:3] == ['apt-get', '-y', 'purge'] and not self.keep_kernels:
            self.kernels = [k for k in self.kernels if k not in argv[3:]]
        if argv[0] == 'findmnt':
            return subprocess.CompletedProcess(argv, 0, '/dev/sda2\n', '')
        if argv[0] == 'lsblk':
            return subprocess.CompletedProcess(argv, 0, 'sda\n', '')
        if argv[0] == 'dpkg-query' and argv[-1] == 'cuems-common':
            return subprocess.CompletedProcess(argv, 0 if self.installed else 1,
                                               'install ok installed' if self.installed else '', '')
        if argv[:2] == ['apt-get', 'install'] or ('apt-get' in argv and 'install' in argv):
            self.installed = True
            for word in argv:
                name = pathlib.PurePath(word).name.split('_')[0].split('=')[0]
                if name.startswith('linux-image-') and name not in self.kernels:
                    self.kernels.append(name)
            self.at_install = {'image-release': self.exists('etc/cuems/image-release')}
            if self.theme_in_packages:
                self.write('usr/share/plymouth/themes/formitgo/formitgo.plymouth', '[Plymouth Theme]\n')
            if self.grub_picture:
                self.write('usr/share/plymouth/themes/formitgo/grub.png', 'PNG\n')
            if self.grub_helper:
                self.write('usr/lib/cuems/bin/cuems-grub-quiet', '#!/bin/sh\n')
        if argv[0] == 'update-grub':
            self.at_grub = self.exists(BOOT_SCREEN_CFG)
        if argv[0] == 'cuems-set-role':
            self.at_role = self.read('etc/cuems/settings.xml')
        return subprocess.CompletedProcess(argv, 0, '', '')

    def index(self, word):
        return next(i for i, c in enumerate(self.commands) if word in ' '.join(c))


@pytest.fixture
def setup(tmp_path):
    data = manifest_for(tmp_path)
    return Box(tmp_path / 'box', data), data


def go(box, data, trial=False, token=TOKEN):
    onbox.install(box.root, data, trial=trial, commit='abc1234', token=token, run=box.run,
                  today='2026-01-02')


def test_it_installs_everything_in_one_apt_run_with_the_local_files(setup):
    box, data = setup
    go(box, data)
    installs = [c for c in box.commands if 'apt-get' in c and 'install' in c]
    assert len(installs) == 1
    line = ' '.join(installs[0])
    assert '--no-install-recommends' in line and 'openssh-server' in line
    assert data['kernel'] in line
    assert all(f'/root/recipe/debs/{e["file"]}' in line for e in data['local'])


def test_the_image_release_is_there_before_the_packages(setup):
    box, data = setup
    go(box, data, trial=True)
    assert box.at_install['image-release']
    release = box.read('etc/cuems/image-release')
    assert release == ('IMAGE_ID=base-bookworm-20260101.1\nBUILD_DATE=2026-01-02\nRECIPE_COMMIT=abc1234\n'
                       'TRIAL=yes\n')


def test_the_born_state_is_set_by_the_role_command_on_the_templates(setup):
    box, data = setup
    go(box, data)
    assert ['cuems-set-role', 'controller'] in box.commands
    assert '00000000-0000-0000-0000-000000000000' in box.at_role
    assert 'AP_ARMED=no' in box.read('etc/cuems/net-mode.conf')
    assert ['systemctl', 'disable', 'cuems-nodeconf.service'] in box.commands
    assert ['install', '-d', '-o', 'olad', '-g', 'olad', '-m', '0755', '/etc/ola'] in box.commands
    assert ['systemctl', 'enable', 'olad.service'] in box.commands
    assert box.read('etc/initramfs-tools/conf.d/resume') == 'RESUME=none\n'


def test_nothing_changes_the_network_or_reboots_or_arms(setup):
    """A reboot before the seal would move the ports and cut the access."""
    box, data = setup
    go(box, data)
    words = [' '.join(c) for c in box.commands]
    assert not any(re.search(r'reboot|poweroff|cuems-net-mode|cuems-platform|ifup|ifdown|'
                             r'networking', w) for w in words), words
    assert not box.exists('var/lib/cuems/firstboot.armed')


def test_the_services_the_packages_started_are_stopped_last(setup):
    box, data = setup
    go(box, data)
    assert box.index('systemctl stop cuems-controller.target') > box.index('cuems-set-role')
    assert box.index('systemctl stop') > box.index('apt-get -y')


def test_packages_behind_the_lock_are_brought_to_it_before_the_install(setup):
    """The installer's disk holds the netinst versions; the manifest locks the snapshot's."""
    box, data = setup
    data['packages'] = {'libssl3': '3.0.22-1~deb12u2', 'openssl': '3.0.22-1~deb12u2',
                        'zzz-not-on-the-disk': '1'}
    plain = box.run

    def run(argv, **kwargs):
        if argv[0] == 'dpkg-query' and argv[1] == '-W' and argv[-1].startswith('-f=${Package}'):
            box.commands.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 0, 'libssl3=3.0.20-1~deb12u2\nopenssl=3.0.22-1~deb12u2\n', '')
        return plain(argv, **kwargs)

    onbox.install(box.root, data, trial=False, commit='abc1234', token=TOKEN, run=run,
                  today='2026-01-02')
    pins = [' '.join(c) for c in box.commands if 'apt-get' in c and '--allow-downgrades' in c]
    assert len(pins) == 1 and 'libssl3=3.0.22-1~deb12u2' in pins[0]
    assert 'openssl=' not in pins[0] and 'zzz-not-on-the-disk' not in pins[0]
    assert box.index('--allow-downgrades') > box.index('apt-get update')
    assert box.index('--allow-downgrades') < box.index('--no-install-recommends')


def test_a_snapshot_pins_apt_and_without_one_the_sources_are_left(setup, tmp_path):
    box, data = setup
    go(box, data)
    assert 'snapshot.debian.org/archive/debian/20260101T000000Z' in box.read(
        'etc/apt/sources.list')
    other = Box(tmp_path / 'other', dict(data, snapshot=None))
    other.write('etc/apt/sources.list', 'deb http://example bookworm main\n')
    go(other, dict(data, snapshot=None), trial=True)
    assert other.read('etc/apt/sources.list') == 'deb http://example bookworm main\n'


@pytest.mark.parametrize('prepare, word', [
    (lambda b: setattr(b, 'installed', True), 'fresh'),
    (lambda b: b.write('opt/cuems_library/projects/p/x', '1'), 'projects'),
    (lambda b: b.write('etc/debian_version', '11.1\n'), 'Debian 12'),
])
def test_it_refuses_a_box_that_is_not_a_fresh_debian_12(setup, prepare, word):
    box, data = setup
    prepare(box)
    with pytest.raises(onbox.Refused, match=word):
        go(box, data)
    assert not any('apt-get' in c for c in box.commands)
    assert not box.exists('etc/cuems/image-release')


def test_a_failed_command_stops_there(setup):
    box, data = setup
    box.fail = 'apt-get -y'
    with pytest.raises(onbox.Failed, match='apt-get'):
        go(box, data)
    assert not any(c[0] == 'cuems-set-role' for c in box.commands)


# --- the boot screen ---------------------------------------------------------------

def test_the_shipped_package_list_holds_everything_the_manifest_asks_for():
    """image-check compares a disk with the list: a package asked for and not
    listed makes every install look wrong."""
    data = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    assert set(data['debian']) - set(data['packages']) == set()
    for entry in data['local']:
        assert data['packages'].get(entry['package']) == entry['version'], entry['package']


def test_the_shipped_manifest_installs_what_draws_the_boot_screen():
    """--no-install-recommends: the part that draws text has to be named too."""
    data = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    assert {'plymouth', 'plymouth-label'} <= set(data['debian'])


def test_the_boot_screen_is_chosen_and_the_boot_files_are_made_again(setup):
    """No package chooses it: an upgrade must change nothing on a box."""
    box, data = setup
    go(box, data)
    select = box.index('plymouth-set-default-theme formitgo')
    initramfs = box.index('update-initramfs -u -k all')
    assert box.index('apt-get -y') < select < initramfs < box.index('update-grub')
    assert box.at_grub, 'grub.cfg was made before the kernel line was there'


def test_splash_is_added_to_the_kernel_line_and_nothing_there_is_lost(setup, tmp_path):
    box, data = setup
    go(box, data)
    script = (f'GRUB_CMDLINE_LINUX_DEFAULT="quiet other=1"; . "{box.root / BOOT_SCREEN_CFG}"; '
              'printf %s "$GRUB_CMDLINE_LINUX_DEFAULT"')
    done = subprocess.run(['sh', '-ec', script], capture_output=True, text=True, check=True)
    assert done.stdout == 'quiet other=1 splash loglevel=3 vt.global_cursor_default=0'


def sourced(box, name):
    script = f'. "{box.root / BOOT_SCREEN_CFG}"; printf %s "${name}"'
    return subprocess.run(['sh', '-ec', script], capture_output=True, text=True, check=True).stdout


def test_grub_shows_the_picture_of_the_theme_and_leaves_its_wait_to_cuems_common(setup):
    """The two seconds with Esc for the menu come from cuems-common's 09_cuems_esc_menu (it
    acts on "splash"). GRUB_TIMEOUT_STYLE=hidden gave no key: it must not be set here."""
    box, data = setup
    go(box, data)
    assert sourced(box, 'GRUB_BACKGROUND') == '/usr/share/plymouth/themes/formitgo/grub.png'
    assert sourced(box, 'GRUB_GFXMODE') == 'auto'
    assert sourced(box, 'GRUB_GFXPAYLOAD_LINUX') == 'keep'
    text = (box.root / BOOT_SCREEN_CFG).read_text()
    assert 'GRUB_TIMEOUT' not in text


def test_the_loading_lines_are_taken_out_of_grub_cfg_after_update_grub(setup):
    box, data = setup
    go(box, data)
    assert box.index('update-grub') < box.index('/usr/lib/cuems/bin/cuems-grub-quiet')


def test_packages_without_the_boot_screen_fail_the_install(setup):
    """Or the box would boot with Debian's own screen, and nobody would be told."""
    box, data = setup
    box.theme_in_packages = False
    with pytest.raises(onbox.Failed, match='boot screen'):
        go(box, data)
    assert not any(c[0] in ('plymouth-set-default-theme', 'update-grub') for c in box.commands)
    assert not box.exists(BOOT_SCREEN_CFG)


@pytest.mark.parametrize('command', ['plymouth-set-default-theme', 'update-initramfs', 'update-grub'])
def test_a_boot_screen_command_that_fails_is_not_passed_over(setup, command):
    box, data = setup
    box.fail = command
    with pytest.raises(onbox.Failed, match=command):
        go(box, data)


@pytest.mark.parametrize('missing, match', [('grub_picture', 'grub.png'), ('grub_helper', 'cuems-grub-quiet')])
def test_packages_without_the_grub_picture_or_its_helper_fail_the_install(setup, missing, match):
    """GRUB ignores a background that is not there without a word, and the box would show
    Debian's own GRUB screen; the helper would fail after update-grub with a bare error."""
    box, data = setup
    setattr(box, missing, False)
    with pytest.raises(onbox.Failed, match=match):
        go(box, data)
    assert not any(c[0] in ('plymouth-set-default-theme', 'update-grub') for c in box.commands)
    assert not box.exists(BOOT_SCREEN_CFG)


# --- Companion ---------------------------------------------------------------------

def test_companion_is_installed_by_its_own_installer_after_the_packages(setup):
    box, data = setup
    go(box, data)
    unpack = box.index('tar -xzf /root/recipe/companion.tar.gz')
    script = box.index('bash /root/recipe/companion/install-companion.sh')
    assert box.index('--no-install-recommends') < unpack < script


def test_companion_is_stopped_with_the_rest(setup):
    """Its installer starts it; a running one writes its identity again after the seal."""
    box, data = setup
    go(box, data)
    script = box.index('install-companion.sh')
    assert box.index('systemctl stop companion-udev-sync.path') > script
    assert box.index('systemctl stop companion.service') > script


def test_a_trial_manifest_without_companion_installs_none(setup):
    box, data = setup
    go(box, dict(data, companion=None), trial=True)
    assert not any('tar' in c[0] or 'install-companion' in ' '.join(c) for c in box.commands)


def test_a_companion_installer_that_fails_fails_the_install(setup):
    box, data = setup
    box.fail = 'install-companion.sh'
    with pytest.raises(onbox.Failed, match='install-companion'):
        go(box, data)


def test_the_shipped_manifest_brings_neither_companion_nor_the_bridge_but_what_it_links_to():
    """Both are installed per site (Ion 2026-12-17). Companion's installer runs an apt-get
    of its own when one of these is missing, and the boxes have no updates: they stay."""
    data = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    assert not data.get('companion')
    assert not any(e['package'] == 'cuems-power-bridge' for e in data['local'])
    assert 'cuems-power-bridge' not in data['packages']
    assert not any(g['id'] in ('power-bridge', 'snapshot') for g in data['gaps'])
    assert {'libusb-1.0-0', 'libudev1', 'libfontconfig1'} <= set(data['debian'])
    assert not any(g['id'] == 'companion' for g in data['gaps'])


# --- the preseed -----------------------------------------------------------------------

def render(**changes):
    options = dict(org_key=ORG_KEY, root_size_mb=16000, snapshot=None, hostname='cuemsbuild',
                   token=TOKEN)
    options.update(changes)
    return preseed.render(**options)


def active(text):
    return [line for line in text.splitlines() if line.strip() and not line.startswith('#')]


def test_the_preseed_leaves_no_placeholder_and_carries_the_key():
    text = render()
    assert '@@' not in text and ORG_KEY in text


def test_the_person_at_the_box_chooses_and_confirms_the_disk():
    """An answer file that picks a disk erases whichever one it picks."""
    lines = '\n'.join(active(render()))
    for question in ('partman-auto/disk', 'partman/confirm ', 'partman/confirm_nooverwrite',
                     'partman-partitioning/confirm_write_new_label', 'grub-installer/bootdev'):
        assert question not in lines, question


def test_one_root_of_a_fixed_size_no_swap_and_the_removable_loader():
    text = render()
    assert '16000 16000 16000 ext4' in text and 'linux-swap' not in text
    assert 'partman-basicfilesystems/no_swap boolean false' in text
    assert 'grub-installer/force-efi-extra-removable boolean true' in text


def test_only_the_org_key_gets_in_and_there_is_no_user_or_password():
    text = render()
    assert 'passwd/make-user boolean false' in text
    assert re.search(r'passwd/root-password-crypted password \*\n', text)
    assert 'tasksel tasksel/first multiselect\n' in text


@pytest.mark.parametrize('changes', [
    {'org_key': ''}, {'org_key': 'not a key'}, {'org_key': ORG_KEY + "\n'; reboot; '"},
    {'org_key': ORG_KEY + " $(x)"}, {'root_size_mb': 100}, {'snapshot': 'x'},
    {'hostname': 'a b'}])
def test_the_preseed_refuses_what_it_cannot_put_safely(changes):
    with pytest.raises(ValueError):
        render(**changes)


@pytest.mark.skipif(not shutil.which('debconf-set-selections'), reason='no debconf here')
def test_debconf_reads_the_preseed(tmp_path):
    path = tmp_path / 'preseed.cfg'
    path.write_text(render(snapshot='20260101T000000Z'))
    done = subprocess.run(['debconf-set-selections', '--checkonly', str(path)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# --- the package list, and what the seal now removes -----------------------------------

def test_lock_prints_the_installed_packages_of_a_disk(tmp_path, capsys):
    status = tmp_path / 'var/lib/dpkg'
    status.mkdir(parents=True)
    (status / 'status').write_text(
        'Package: b\nStatus: install ok installed\nVersion: 2\n\n'
        'Package: a\nStatus: install ok installed\nVersion: 1\n\n'
        'Package: gone\nStatus: deinstall ok config-files\nVersion: 3\n\n')
    assert lock.main(['--root', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {'a': '1', 'b': '2'}


def test_lock_refuses_a_tree_without_a_package_database(tmp_path):
    assert lock.main(['--root', str(tmp_path)]) == 2


# --- found by review -----------------------------------------------------------------

@pytest.mark.parametrize('prepare', [
    lambda b: (b.root / 'etc/cuems-build-box').unlink(),
    lambda b: b.write('etc/cuems-build-box', 'b2' * 16 + '\n')])
def test_a_box_without_this_builds_mark_is_not_touched(setup, prepare):
    """Any fresh Debian 12 would pass the other checks: a mistyped address."""
    box, data = setup
    prepare(box)
    with pytest.raises(onbox.Refused, match='build box'):
        go(box, data)
    assert box.commands == [] and not box.exists('etc/cuems/image-release')


@pytest.mark.parametrize('token', ['', 'short', 'x y' * 12, "a1';reboot;'" + 'a' * 30])
def test_a_token_that_is_not_one_is_refused(tmp_path, token):
    data = manifest_for(tmp_path)
    path = tmp_path / 'm.json'
    path.write_text(json.dumps(data))
    with pytest.raises(install.Refused, match='token'):
        install.plan('root@box.test', path, [tmp_path], trial=True, commit='abc', token=token)


@pytest.mark.parametrize('host', ['0', '0.0.0.0', 'root@ip6-localhost', 'ip6-loopback'])
def test_more_names_of_this_machine(host):
    with pytest.raises(install.Refused):
        install.check_target(host, own_names=set())


def test_the_preseed_marks_the_box_with_the_token():
    assert f'echo "{TOKEN}" > /etc/cuems-build-box' in render()
    with pytest.raises(ValueError):
        render(token='x; reboot')


def test_the_command_makes_a_new_token_and_says_it(tmp_path, capsys):
    key = tmp_path / 'org.pub'
    key.write_text(ORG_KEY + '\n')
    tokens = []
    for _ in range(2):
        assert preseed.main(['--org-key', str(key), '--root-size-mb', '16000']) == 0
        out = capsys.readouterr()
        tokens.append(re.search(r'--box-token ([0-9a-f]{32})', out.err).group(1))
        assert tokens[-1] in out.out
    assert tokens[0] != tokens[1]


def test_initramfs_takes_every_drivers(setup):
    box, data = setup
    go(box, data)
    assert box.read('etc/initramfs-tools/conf.d/cuems-modules') == 'MODULES=most\n'


def test_a_released_package_must_come_from_the_released_directory(tmp_path):
    data = manifest_for(tmp_path)
    elsewhere = tmp_path.parent / 'rc1_packages-testing'
    elsewhere.mkdir()
    for entry in data['local']:
        (tmp_path / entry['file']).rename(elsewhere / entry['file'])
    path = tmp_path / 'm.json'
    path.write_text(json.dumps(data))
    with pytest.raises(install.Refused, match='rc1_packages'):
        install.plan('root@box.test', path, [elsewhere, tmp_path], trial=False, commit='abc',
                     token=TOKEN, check_repo=lambda p: None)
    assert install.plan('root@box.test', path, [elsewhere, tmp_path], trial=True, commit='abc', token=TOKEN)


@pytest.mark.parametrize('image_id', ['base-test', 'base-bookworm-2026.1', 'base-bookworm-20260101'])
def test_an_image_to_capture_has_a_dated_id(tmp_path, image_id):
    assert any('id' in r for r in mf.not_capturable(manifest_for(tmp_path, id=image_id)))


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'user.email=t@x', '-c', 'user.name=t',
                    '-c', 'commit.gpgsign=false', *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path.parent / 'repo'
    for rel in ('recipe/on-box', 'images/m.json'):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text('x')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'x')
    return root


def test_a_clean_recipe_and_its_own_manifest_pass(repo):
    install.check_clean_recipe(repo / 'images/m.json', repo=repo)


@pytest.mark.parametrize('dirty', [
    lambda r: (r / 'recipe/templates-new.xml').write_text('x'),
    lambda r: (r / 'images/m.json').write_text('changed')])
def test_an_untracked_or_changed_input_stops_a_capture_install(repo, dirty):
    dirty(repo)
    with pytest.raises(install.Refused, match='commit'):
        install.check_clean_recipe(repo / 'images/m.json', repo=repo)


def test_a_manifest_from_outside_the_repository_stops_a_capture_install(repo, tmp_path):
    other = tmp_path / 'm.json'
    other.write_text('x')
    with pytest.raises(install.Refused, match='repository'):
        install.check_clean_recipe(other, repo=repo)


def test_the_login_screen_shows_the_key_to_compare_at_the_first_contact():
    """No user, no password: nobody can read the fingerprint at the console later."""
    assert ('ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub > '
            '/etc/issue.d/cuems-build-box.issue') in render()


def test_no_disc_stays_in_the_package_sources():
    """Installed from a DVD, a cdrom entry would make every apt update ask for it."""
    assert 'd-i apt-setup/disable-cdrom-entries boolean true' in active(render())


def test_the_installer_will_not_ask_for_a_root_password():
    """user-setup-ask takes an empty value or "!" as nothing preseeded, and asks
    for a password (seen on a box). Any other value is used as it is; "*" locks."""
    line = next(l for l in active(render()) if 'passwd/root-password-crypted' in l)
    assert line.split()[-1] not in ('password', '!')
    assert line.split()[-1].startswith('*')


def test_the_recipe_locks_root_whatever_the_installer_left(setup):
    box, data = setup
    go(box, data)
    commands = [' '.join(c) for c in box.commands]
    lock = commands.index('usermod -p * root')
    assert lock < next(i for i, c in enumerate(commands) if c.startswith('apt-get'))


def test_the_installer_waits_before_it_reboots():
    """Answering the last notice reboots at once, with the install USB still in."""
    assert not any('finish-install/reboot_in_progress' in l for l in active(render()))


# --- what the installer does that the text alone does not show -------------------

def partition_lines():
    """The recipe's partitions, in order, each as its words."""
    text = re.sub(r'\\\n', ' ', render(root_size_mb=32000))
    recipe = next(l for l in text.splitlines() if 'partman-auto/expert_recipe string' in l)
    words = recipe.split('::', 1)[1].split()
    parts, current = [], []
    for word in words:
        if word == '.':
            parts.append(current)
            current = []
        else:
            current.append(word)
    return parts


def test_the_root_is_not_the_recipes_last_partition():
    """The installer gives the last partition all the space left, whatever its
    maximum (partman-auto create_partitions): another one must come after root."""
    parts = partition_lines()
    assert len(parts) == 3
    assert parts[1][:3] == ['32000', '32000', '32000'] and 'mountpoint{' in parts[1]
    assert parts[2][:4] == ['1', '1', '-1', 'free']
    assert not any(w.startswith(('mountpoint', 'method', 'format')) for w in parts[2])


def late_commands():
    text = re.sub(r'\\\n', ' ', render())
    return next(l for l in text.splitlines() if 'preseed/late_command' in l)


def spare_command():
    return re.search(r"in-target sh -c '(r=\$\(findmnt [^']*sfdisk [^']*)'", late_commands()).group(1)


def run_spare(tmp_path, partitions, root='vda2'):
    """The command on a made-up sysfs: {name: (number, start, size)}."""
    for name, (number, start, size) in partitions.items():
        folder = tmp_path / 'vda' / name
        folder.mkdir(parents=True)
        (folder / 'partition').write_text(f'{number}\n')
        (folder / 'start').write_text(f'{start}\n')
        (folder / 'size').write_text(f'{size}\n')
        (tmp_path / name).symlink_to(folder)
    script = (f'findmnt() {{ echo /dev/{root}; }}; lsblk() {{ echo vda; }}; '
              'sfdisk() { echo "sfdisk $*"; }; ' + spare_command().replace('/sys/class/block', str(tmp_path)))
    return subprocess.run(['sh', '-c', script], capture_output=True, text=True)


RECIPE_LAYOUT = {'vda1': (1, 2048, 1048576), 'vda2': (2, 1050624, 62500864),
                 'vda3': (3, 63551488, 170000000)}


def test_the_spare_partition_is_deleted(tmp_path):
    done = run_spare(tmp_path, RECIPE_LAYOUT)
    assert done.returncode == 0 and done.stdout.strip() == 'sfdisk --no-reread --delete /dev/vda 3'


@pytest.mark.parametrize('changes', [
    {'vda3': (3, 200000000, 1000)},                       # not what follows the root: data
    {'vda3': (3, 4096, 1000)},                            # before the root
    {'vda4': (4, 233000000, 1000)},                       # more partitions than the recipe makes
    {'vda3': None},                                       # no third partition
])
def test_nothing_is_deleted_on_any_other_layout(tmp_path, changes):
    layout = {k: v for k, v in dict(RECIPE_LAYOUT, **changes).items() if v}
    done = run_spare(tmp_path, layout)
    assert done.returncode != 0 and 'sfdisk' not in done.stdout


def test_nothing_is_deleted_when_the_root_is_not_the_second_partition(tmp_path):
    done = run_spare(tmp_path, RECIPE_LAYOUT, root='vda3')
    assert done.returncode != 0 and 'sfdisk' not in done.stdout


def test_a_spare_left_behind_is_said_by_the_installer():
    """The installer reports the late commands' LAST status only."""
    assert late_commands().rstrip().endswith('sfdisk --no-reread --delete "/dev/$k" 3\'')


def test_old_boot_loaders_are_taken_off_the_efi_partition(tmp_path):
    """The installer does not format an EFI partition that has a file system, so
    another system's loader stays on it, and a box booted that one."""
    command = re.search(r"in-target sh -c '(find /boot/efi/EFI [^']*)'", late_commands()).group(1)
    for name in ('BOOT', 'debian', 'ubuntu', 'Microsoft', 'old system'):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'grubx64.efi').write_text('x')
    (tmp_path / 'stray.efi').write_text('x')
    subprocess.run(['sh', '-c', command.replace('/boot/efi/EFI', str(tmp_path))], check=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['BOOT', 'debian']


def test_a_box_with_a_partition_after_the_root_is_refused(setup):
    """The first boot grows the root to the end of the disk: nothing may follow it."""
    box, data = setup
    box.disk(('sda1', 1, 2048), ('sda2', 2, 1050624), ('sda3', 3, 63551488))
    with pytest.raises(onbox.Refused, match='after the root'):
        go(box, data)
    assert not any('apt-get' in c for c in box.commands)


def test_a_disk_that_cannot_be_read_refuses_the_box(setup):
    box, data = setup
    shutil.rmtree(box.root / 'sys')
    with pytest.raises(onbox.Refused, match='after the root'):
        go(box, data)


def test_the_installer_asks_which_network_port():
    """Preseeded "auto" with the answers on the stick (read before the network is
    set up): netcfg found no link in time, took the Wi-Fi, remembered it, and on
    the next try restored it although it had found the cable (netcfg
    netcfg_get_interface; seen on a box)."""
    assert not any('netcfg/choose_interface' in line for line in active(render()))


def test_a_port_is_given_time_to_find_its_cable():
    """The default is 3 s; a 1 Gb port on a box took a little longer."""
    assert 'd-i netcfg/link_wait_timeout string 15' in active(render())


def test_the_settings_template_carries_the_audio_mixer():
    """Without <audiomixer> the node engine cannot start the JACK mixer and every AudioCue is
    silent while nothing else fails (found on test3, 2026-12-03). cuems-utils rc18 lacks it."""
    from xml.etree import ElementTree as ET
    template = pathlib.Path(__file__).resolve().parent.parent / 'recipe' / 'templates' / 'settings.xml'
    mixer = ET.parse(template).getroot().find('./Settings/node/audiomixer')
    assert mixer is not None
    assert (mixer.findtext('path') or '').strip() == '/usr/bin/jack-volume'


# --- the kernel (plan, D3: the fleet's kernel, from the snapshot that still has it) ---------

FLEET_KERNEL = {'package': 'linux-image-6.1.0-44-amd64', 'version': '6.1.164-1',
                'snapshot': '20260501T000000Z', 'archive': 'debian-security'}


def test_a_kernel_with_its_own_snapshot_is_well_formed(tmp_path):
    mf.validate(manifest_for(tmp_path, kernel=dict(FLEET_KERNEL)))
    assert mf.kernel_package(manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))) == FLEET_KERNEL['package']
    assert mf.kernel_package(manifest_for(tmp_path)) == 'linux-image-6.1.0-1-amd64'


@pytest.mark.parametrize('change', [
    {'archive': 'ubuntu'}, {'snapshot': 'yesterday'}, {'version': 'x; rm -rf /'},
    {'package': 'linux image'}, {'extra': 'word'}])
def test_a_kernel_object_with_a_wrong_word_is_refused(tmp_path, change):
    with pytest.raises(ValueError):
        mf.validate(manifest_for(tmp_path, kernel={**FLEET_KERNEL, **change}))


def test_the_fleet_kernel_comes_at_its_exact_version_from_its_own_snapshot(tmp_path):
    data = manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))
    box = Box(tmp_path / 'box', data)
    go(box, data)
    own = box.root / onbox.KERNEL_APT
    assert (own / 'sources.list').read_text() == (
        'deb [check-valid-until=no] http://snapshot.debian.org/archive/'
        'debian-security/20260501T000000Z/ bookworm-security main\n')
    # Only the kernel's own apt sees that snapshot: the image's sources never name it.
    assert '20260501' not in box.read('etc/apt/sources.list')
    assert not any('20260501' in p.read_text() for p in (box.root / 'etc/apt').rglob('*.list'))
    fetch = [c for c in box.commands if c[0] == 'apt-get' and f'Dir::State::Lists={own}/lists' in c]
    assert [c[-1] for c in fetch] == ['update', 'linux-image-6.1.0-44-amd64=6.1.164-1']
    assert all(f'Dir::Etc::SourceList={own}/sources.list' in c
               and f'Dir::Etc::SourceParts={own}/parts' in c for c in fetch)
    # Installed as that file, in the one install with everything else; never by name, so
    # apt cannot take it (or anything else) from another source.
    install_line = next(c for c in box.commands if c[0] == 'apt-get' and '--no-install-recommends' in c)
    assert str(own / 'debs' / 'linux-image-6.1.0-44-amd64_6.1.164-1_amd64.deb') in install_line
    assert not any(w.startswith('linux-image-6.1.0-44-amd64=') for w in install_line)
    assert box.index('download') < box.commands.index(install_line)
    # The installer's kernel and the metapackage go, after the boot files, with the question
    # about the running kernel answered first.
    purge = box.index('apt-get -y purge')
    assert set(box.commands[purge][3:]) == {'linux-image-6.1.0-50-amd64', 'linux-image-amd64'}
    assert box.index('update-grub') < next(
        i for i, c in enumerate(box.commands)
        if c[0] == 'debconf-set-selections' and c[-1].endswith('/kernel.selections')) < purge
    # Debian's answer is put back after the purge: the image ships it.
    answers = [i for i, c in enumerate(box.commands)
               if c[0] == 'debconf-set-selections' and c[-1].endswith('/kernel.selections')]
    assert len(answers) == 2 and answers[0] < purge < answers[1]
    assert box.read(f'{onbox.STAGE}/kernel.selections') == onbox.ABORT_REMOVING + '\n'
    assert box.kernels == ['linux-image-6.1.0-44-amd64']


def test_a_kernel_download_that_leaves_no_file_fails_the_install(tmp_path):
    data = manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))
    box = Box(tmp_path / 'box', data)
    run = box.run
    box.run = lambda argv, **kw: (subprocess.CompletedProcess(argv, 0, '', '')
                                  if 'download' in argv else run(argv, **kw))
    with pytest.raises(onbox.Failed, match='left 0 files'):
        go(box, data)


def test_a_kernel_that_will_not_go_fails_the_install(tmp_path):
    data = manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))
    box = Box(tmp_path / 'box', data)
    box.keep_kernels = True
    with pytest.raises(onbox.Failed, match='not linux-image-6.1.0-44-amd64 alone'):
        go(box, data)


def test_a_kernel_named_by_package_alone_still_installs_and_keeps_one_kernel(setup):
    box, data = setup
    go(box, data)
    assert not (box.root / onbox.KERNEL_APT).exists()
    assert box.kernels == ['linux-image-6.1.0-1-amd64']


@pytest.mark.parametrize('kernel', ['linux-image-amd64', 'linux-image-rt-amd64'])
def test_a_metapackage_named_as_the_kernel_is_refused_by_the_manifest(tmp_path, kernel):
    with pytest.raises(ValueError, match='not a metapackage'):
        mf.validate(manifest_for(tmp_path, kernel=kernel))
    with pytest.raises(ValueError):
        mf.validate(manifest_for(tmp_path, kernel={**FLEET_KERNEL, 'package': kernel}))


def test_the_kernel_check_on_the_box_still_refuses_a_metapackage(tmp_path):
    # A backstop behind the manifest: only_the_kernel itself refuses before removing anything.
    data = manifest_for(tmp_path)
    data['kernel'] = 'linux-image-amd64'
    box = Box(tmp_path / 'box', data)
    with pytest.raises(onbox.Failed, match='not a kernel with its ABI in the name'):
        onbox.only_the_kernel(box.root, data, lambda a, **k: box.run(a, **k), box.run, {})
    assert not any(c[:3] == ['apt-get', '-y', 'purge'] for c in box.commands)


def test_the_answer_is_put_back_when_the_purge_fails(tmp_path):
    data = manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))
    box = Box(tmp_path / 'box', data)
    box.fail = 'apt-get -y purge'
    with pytest.raises(onbox.Failed):
        go(box, data)
    assert box.read(f'{onbox.STAGE}/kernel.selections') == onbox.ABORT_REMOVING + '\n'
    assert box.commands[-1][0] == 'debconf-set-selections'


def test_kernels_that_cannot_be_listed_fail_the_install(tmp_path):
    data = manifest_for(tmp_path, kernel=dict(FLEET_KERNEL))
    box = Box(tmp_path / 'box', data)
    box.kernels_unreadable = True
    with pytest.raises(onbox.Failed, match='cannot list the kernels'):
        go(box, data)
    assert not any(c[:3] == ['apt-get', '-y', 'purge'] for c in box.commands)

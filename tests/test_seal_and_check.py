# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""seal and image-check on a made-up installed tree.

They prove what is removed, what is written and what is refused. They do not
prove that a sealed disk boots: that is AC2 to AC7 on a box.
Every name, address and key here is invented.
"""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import xml.etree.ElementTree as ET

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def load(name, rel):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / rel))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


seal = load('seal', 'recipe/seal')
check = load('image_check', 'recipe/image-check')
tree_mod = seal.imagetree

SENTINEL = '00000000-0000-0000-0000-000000000000'
ORG_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexampleOrgKeyOnly org@example'
# Built in pieces so that this file does not itself look like a leaked key.
PRIVATE_KEY = '-----BEGIN OPENSSH ' + 'PRIVATE KEY-----\nabc\n-----END OPENSSH ' + 'PRIVATE KEY-----\n'
IMAGE_ID = 'base-bookworm-20260101.1'
BRIDGE_DEFAULT = 'shelly_password =                         # optional\nauto_play = false\n'
PACKAGES = {'cuems-common': '1.0', 'base-files': '12', 'cuems-utils': '0.1.0rc18',
            'cloud-guest-utils': '0.33', 'gdisk': '1.0', 'isc-dhcp-client': '4.4',
            'openssh-server': '9.2'}


class Image:
    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.owned = []

    def write(self, rel, text='', owned=False, mode=None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if mode:
            path.chmod(mode)
        if owned:
            self.owned.append('/' + rel)
        return path

    def link(self, rel, target):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)

    def read(self, rel):
        return (self.root / rel).read_text()

    def exists(self, rel):
        return os.path.lexists(self.root / rel)

    def dpkg(self, extra_packages=()):
        names = list(PACKAGES) + list(extra_packages)
        status = ''.join(f'Package: {n}\nStatus: install ok installed\n'
                         f'Version: {PACKAGES.get(n, "1")}\n\n' for n in names)
        self.write('var/lib/dpkg/status', status)
        self.write('var/lib/dpkg/info/cuems-common.list', '\n'.join(self.owned) + '\n')


def installed(root):
    """What the recipe leaves before the seal: it has keys, an identity and logs."""
    i = Image(root)
    i.write('etc/debian_version', '12.13\n')
    for driver in ('iHD', 'radeonsi'):
        i.write(f'usr/lib/x86_64-linux-gnu/dri/{driver}_drv_video.so', 'ELF')
    i.write('etc/cuems/image-release', f'IMAGE_ID={IMAGE_ID}\nBUILD_DATE=2026-01-01\n')
    i.write('etc/hostname', 'buildbox\n')
    i.write('etc/hosts', '127.0.0.1\tlocalhost\n127.0.1.1\tbuildbox\n'
                         '127.0.0.1\tcontroller.local\t# cuems-set-role\n')
    i.write('etc/shadow-', 'root:$y$j9T$typedAtTheInstaller:1::::::\n')
    i.write('etc/passwd', 'root:x:0:0::/root:/bin/bash\n'
                          'sync:x:4:65534::/bin:/bin/sync\n'
                          'cuems:x:994:994::/var/lib/cuems:/usr/sbin/nologin\n'
                          'cuems-admin:x:1000:1000::/home/cuems-admin:/bin/bash\n')
    i.write('etc/shadow', 'root:!:1::::::\nsync:*:1::::::\ncuems:!:1::::::\n'
                          'cuems-admin:$y$j9T$publishedDefault:1::::::\n')
    i.write('etc/sudoers.d/50-cuems-admin', 'cuems-admin ALL=(ALL) ALL\n', owned=True)
    i.write('etc/fstab', 'UUID=a / ext4 defaults 0 1\nUUID=b /boot/efi vfat umask=0077 0 1\n')
    i.write('etc/machine-id', '0123456789abcdef0123456789abcdef\n')
    i.write('var/lib/dbus/machine-id', '0123456789abcdef0123456789abcdef\n')
    for kind in ('rsa', 'ed25519'):
        i.write(f'etc/ssh/ssh_host_{kind}_key', PRIVATE_KEY)
        i.write(f'etc/ssh/ssh_host_{kind}_key.pub', 'pub\n')
    i.write('etc/ssl/certs/apache-selfsigned.crt', 'cert\n')
    i.write('etc/ssl/private/apache-selfsigned.key', PRIVATE_KEY)
    i.write('etc/ssl/private/ssl-cert-snakeoil.key', PRIVATE_KEY)
    i.write('etc/ssl/certs/ssl-cert-snakeoil.pem', 'cert\n')
    i.write('etc/cuems/power-bridge.key', PRIVATE_KEY)
    i.write('etc/cuems/power-bridge.key.pub', 'pub\n')
    i.write('usr/share/cuems/power-bridge.conf.default', BRIDGE_DEFAULT, owned=True)
    i.write('etc/cuems/power-bridge.conf', BRIDGE_DEFAULT)
    i.write('etc/cuems/ssh/cuems-org.pub', ORG_KEY + '\n', owned=True)
    i.write('home/cuems-admin/.ssh/authorized_keys', ORG_KEY + '\n')
    i.write('home/cuems-admin/.bash_history', 'ssh somewhere\n')
    # sudo leaves this the first time a member of the sudo group uses it.
    i.write('home/cuems-admin/.sudo_as_admin_successful', '')
    i.write('root/.bash_history', 'passwd\n')
    i.write('root/.bashrc', '# from base-files\n')
    i.write('etc/cuems/settings.xml', '<s><uuid>11111111-2222-4333-8444-555555555555</uuid></s>\n')
    i.write('etc/cuems/network_map.xml',
            '<m><uuid>0367f391-ebf4-48b2-9f26-000000000001</uuid></m>\n', owned=True)
    i.write('etc/cuems/default_mappings.xml', '<d/>\n')
    i.write('etc/cuems/master.ip', '')
    i.write('etc/cuems/master.lock', '')
    i.write('etc/cuems/net-mode.conf', 'NET_MODE=auto\nAP_ARMED=no\n')
    i.write('etc/avahi/services/cuems.service', '<x>uuid=11111111-2222-4333-8444-555555555555</x>\n')
    for k in ('firstrun', 'master', 'slave'):
        i.write(f'usr/share/cuems/cuems.service.{k}',
                f'<s><txt-record>uuid={SENTINEL}</txt-record></s>\n', owned=True)
    i.write('etc/network/interfaces', 'auto lo\niface lo inet loopback\n')
    i.write('etc/network/interfaces.cuems-controller', 'x\n')
    i.write('var/lib/cuems/.admin-bootstrapped', '')
    # Made while the recipe installs, on the build box's graphics.
    i.write('var/lib/cuems/.cache/mesa_shader_cache/index', 'shaders')
    i.write('var/lib/cuems/.cache/mesa_shader_cache/0d/entry', 'shaders')
    i.write('var/lib/cuems/tpm.json', '{"tpm_ek": "%s"}\n' % ('ab' * 32))
    i.write('var/lib/cuems/set-role.switched-off', 'cuems-power-bridge.service\n')
    i.write('var/lib/dhcp/dhclient.bond0.leases', 'lease { fixed-address 10.9.8.7; }\n')
    i.write('var/lib/systemd/random-seed', 'seed')
    i.write('var/log/journal/0123/system.journal', 'journal')
    i.write('var/log/syslog', 'lines\n')
    i.write('var/log/apt/history.log', 'lines\n')
    i.write('var/lib/apt/lists/deb.example_dists_x', 'index\n')
    i.write('var/lib/apt/lists/lock', '')
    (i.root / 'opt/cuems_library/projects').mkdir(parents=True)
    (i.root / 'opt/cuems_library/media').mkdir(parents=True)
    i.write('boot/efi/EFI/BOOT/BOOTX64.EFI', 'loader')
    # Companion, as its installer leaves it: no package owns it, it has run once, and its
    # code holds the first line of a key as text.
    i.write('opt/companion/companion-x64/companion_headless.sh', '#!/bin/sh\n', mode=0o755)
    i.write('opt/companion/companion-x64/resources/main.js', f'k="{PRIVATE_KEY}"\n', mode=0o644)
    i.link('opt/companion/companion-x64/lib.so', 'lib.so.1')
    i.write('usr/local/sbin/companion-sync-udev', '#!/bin/sh\n')
    i.write('var/lib/companion/machid', 'one-box-only')
    i.write('var/lib/companion/v4.3/db.sqlite', 'settings')
    i.link('etc/systemd/system/multi-user.target.wants/companion.service',
           '/etc/systemd/system/companion.service')
    i.write('etc/issue.d/cuems-build-box.issue', '256 SHA256:abc root@buildbox (ED25519)\n')
    i.companion = tree_mod.tree_digest(tree_mod.Tree(i.root), tree_mod.COMPANION)
    i.dpkg()
    return i


MANIFEST = {
    'id': IMAGE_ID,
    'generated': [{'path': path, 'writer': 'test'} for path in (
        'etc/cuems/image-release', 'etc/cuems/settings.xml', 'etc/cuems/network_map.xml',
        'etc/cuems/master.ip', 'etc/cuems/master.lock', 'etc/cuems/net-mode.conf',
        'etc/cuems/power-bridge.conf', 'home/cuems-admin/.ssh/authorized_keys', 'root/.bashrc',
        'usr/local/sbin/companion-sync-udev')],
    'packages': PACKAGES,
}


def manifest_of(image):
    """MANIFEST with the tree checksum of the Companion a good install of it has."""
    return dict(MANIFEST, companion={
        'version': '1+x', 'file': 'c.tar.gz', 'sha256': 'a' * 64,
        'tree_sha256': image.companion})


def findings(image, **options):
    options.setdefault('site_names', ['Villanueva'])
    options.setdefault('deny_uuids', ['99999999-8888-4777-8666-555555555555'])
    options.setdefault('org_key', ORG_KEY + '\n')
    manifest = options.pop('manifest', None) or manifest_of(image)
    return check.check_tree(tree_mod.Tree(image.root), manifest, **options)


def failures(image, **options):
    return [f'{f.kind}: {f.path}: {f.reason}' for f in findings(image, **options)
            if f.level == 'FAIL']


@pytest.fixture
def image(tmp_path):
    return installed(tmp_path / 'img')


@pytest.fixture
def sealed(image):
    seal.seal_tree(tree_mod.Tree(image.root))
    image.dpkg()
    return image


# --- seal ---------------------------------------------------------------------

def test_seal_removes_every_secret_and_trace(sealed):
    for rel in ('etc/ssh/ssh_host_rsa_key', 'etc/ssh/ssh_host_ed25519_key.pub',
                'etc/ssl/certs/apache-selfsigned.crt', 'etc/ssl/private/apache-selfsigned.key',
                'etc/ssl/private/ssl-cert-snakeoil.key', 'etc/cuems/power-bridge.key',
                'etc/cuems/power-bridge.key.pub', 'home/cuems-admin/.bash_history',
                'home/cuems-admin/.sudo_as_admin_successful',
                'root/.bash_history', 'etc/cuems/default_mappings.xml',
                'etc/avahi/services/cuems.service', 'etc/network/interfaces.cuems-controller',
                'var/lib/cuems/set-role.switched-off', 'var/lib/dhcp/dhclient.bond0.leases',
                'var/lib/systemd/random-seed', 'var/log/journal/0123', 'var/log/syslog',
                'var/lib/apt/lists/deb.example_dists_x',
                'etc/issue.d/cuems-build-box.issue', 'var/lib/cuems/tpm.json', 'etc/shadow-',
                'etc/gshadow-', 'var/lib/cuems/.cache/mesa_shader_cache'):
        assert not sealed.exists(rel), rel


def test_seal_keeps_what_the_box_needs(sealed):
    for rel in ('etc/cuems/master.ip', 'etc/cuems/master.lock', 'etc/cuems/net-mode.conf',
                'etc/cuems/power-bridge.conf', 'var/lib/cuems/.admin-bootstrapped',
                'home/cuems-admin/.ssh/authorized_keys', 'root/.bashrc',
                'etc/network/interfaces', 'var/lib/apt/lists/lock'):
        assert sealed.exists(rel), rel
    assert (sealed.root / 'var/log/journal').is_dir()
    # emptied, not removed: it keeps its owner
    assert (sealed.root / 'var/lib/cuems/.cache').is_dir()
    assert (sealed.root / 'opt/cuems_library/projects').is_dir()


def test_seal_leaves_what_the_first_boot_expects(sealed):
    assert sealed.read('etc/machine-id') == ''
    assert os.readlink(sealed.root / 'var/lib/dbus/machine-id') == '/etc/machine-id'
    assert sealed.read('etc/hostname') == 'localhost\n'
    hosts = sealed.read('etc/hosts')
    assert '127.0.1.1\tlocalhost' in hosts and 'buildbox' not in hosts
    assert 'controller.local' in hosts
    settings = sealed.read('etc/cuems/settings.xml')
    assert f'<uuid>{SENTINEL}</uuid>' in settings and '<mac>REPLACE-WITH-NODE-MAC</mac>' in settings
    netmap = ET.fromstring(sealed.read('etc/cuems/network_map.xml').encode())
    node = netmap.find('node_list/node')
    assert node.findtext('uuid') == SENTINEL and node.findtext('ip') == '127.0.0.1'
    assert sealed.exists('var/lib/cuems/firstboot.armed')
    assert not sealed.exists('var/lib/cuems/firstboot.state')


def test_the_arming_file_is_made_last(image, monkeypatch):
    """A seal that fails half way must not leave a disk that looks ready."""
    def broken(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(seal, 'write_documents', broken)
    with pytest.raises(OSError):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert not image.exists('var/lib/cuems/firstboot.armed')


def test_seal_twice_is_the_same(sealed):
    before = {str(p.relative_to(sealed.root)): p.read_bytes()
              for p in sealed.root.rglob('*') if p.is_file() and not p.is_symlink()}
    seal.seal_tree(tree_mod.Tree(sealed.root))
    after = {str(p.relative_to(sealed.root)): p.read_bytes()
             for p in sealed.root.rglob('*') if p.is_file() and not p.is_symlink()}
    assert before == after


def test_seal_refuses_a_tree_with_projects(image):
    image.write('opt/cuems_library/projects/show/script.xml', 'x')
    with pytest.raises(seal.Refused, match='projects'):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert image.exists('etc/ssh/ssh_host_rsa_key')


@pytest.mark.parametrize('rel', ['etc/debian_version', 'etc/cuems/image-release'])
def test_seal_refuses_what_the_recipe_did_not_make(image, rel):
    (image.root / rel).unlink()
    with pytest.raises(seal.Refused):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert image.exists('etc/ssh/ssh_host_rsa_key')


def test_the_command_refuses_the_running_system(capsys):
    assert seal.main(['--root', '/']) == 2
    assert 'running system' in capsys.readouterr().err


def test_the_command_refuses_a_folder_on_the_same_disk_as_the_running_system(
        image, capsys, monkeypatch):
    """A disk to be sealed is mounted: it is another file system."""
    # Said here, not assumed: where tmp is a file system of its own it would not be.
    real_stat = os.stat
    root_device = real_stat('/').st_dev
    resolved = os.path.realpath(image.root)

    def on_the_root_device(path, *a, **k):
        found = real_stat(path, *a, **k)
        if str(path) != resolved:
            return found
        values = list(found)
        values[2] = root_device     # only the device: the inode stays its own
        return os.stat_result(values)
    monkeypatch.setattr(seal.os, 'stat', on_the_root_device)
    assert seal.main(['--root', str(image.root)]) == 2
    assert 'same file system' in capsys.readouterr().err
    assert image.exists('etc/ssh/ssh_host_rsa_key')


# --- nothing outside the tree is ever touched --------------------------------------

@pytest.fixture
def outside(tmp_path):
    out = tmp_path / 'outside'
    out.mkdir()
    (out / 'keep').write_text('mine')
    (out / 'ssh_host_x_key').write_text('mine')
    (out / 'syslog').write_text('mine')
    return out


def intact(outside):
    return sorted(p.name for p in outside.iterdir()) == ['keep', 'ssh_host_x_key', 'syslog'] and all(
        p.read_text() == 'mine' for p in outside.iterdir())


@pytest.mark.parametrize('rel', ['etc/ssh', 'var/log', 'var/lib/apt/lists', 'home/cuems-admin',
                                 'etc/cuems', 'var/lib/dhcp', 'etc/ssl/private',
                                 'var/lib/cuems/.cache'])
def test_a_directory_that_links_outside_is_not_followed(image, outside, rel):
    import shutil
    shutil.rmtree(image.root / rel)
    image.link(rel, outside)
    try:
        seal.seal_tree(tree_mod.Tree(image.root))
    except (seal.Refused, tree_mod.Escapes):
        pass
    assert intact(outside)


@pytest.mark.parametrize('rel', ['etc/hostname', 'etc/cuems/settings.xml', 'etc/machine-id',
                                 'etc/hosts'])
def test_a_file_that_links_outside_is_replaced_not_written_through(image, outside, rel):
    (image.root / rel).unlink()
    image.link(rel, outside / 'keep')
    try:
        seal.seal_tree(tree_mod.Tree(image.root))
    except (seal.Refused, tree_mod.Escapes):
        pass
    assert intact(outside)


def test_an_absolute_link_inside_the_image_means_the_image(image):
    """/var/run -> /run in an image is the image's /run, never the host's."""
    tree = tree_mod.Tree(image.root)
    image.write('run/x', '1')
    image.link('var/run', '/run')
    with pytest.raises(tree_mod.Escapes):
        tree.path('var/run/x')


# --- image-check ------------------------------------------------------------------

def test_a_sealed_tree_passes(sealed):
    assert failures(sealed) == []


def test_the_unsealed_install_does_not(image):
    found = failures(image)
    assert len(found) > 10


PLANTS = {
    # class: (what is planted, a word the finding must carry)
    'a machine id': (lambda i: i.write('etc/machine-id', 'abc\n'), 'machine-id'),
    'a separate dbus machine id': (
        lambda i: ((i.root / 'var/lib/dbus/machine-id').unlink(),
                   i.write('var/lib/dbus/machine-id', 'abc\n')), 'machine-id'),
    'a mappings file': (lambda i: i.write('etc/cuems/default_mappings.xml', '<d/>'), 'default_mappings'),
    'a host key': (lambda i: i.write('etc/ssh/ssh_host_ecdsa_key', 'k'), 'ssh_host_ecdsa_key'),
    'a real uuid in etc/cuems': (
        lambda i: i.write('etc/cuems/settings.xml',
                          '<uuid>12345678-1234-4123-8123-123456789abc</uuid>'), 'uuid'),
    'a template uuid elsewhere in etc': (
        lambda i: i.write('etc/other.conf', 'id=a3811d78-0000-0000-0000-000000000000\n'), 'other.conf'),
    'a denied uuid': (
        lambda i: i.write('etc/x.conf', '99999999-8888-4777-8666-555555555555'), 'x.conf'),
    'a host name': (lambda i: i.write('etc/hostname', 'sala-01\n'), 'hostname'),
    'a private key in etc': (lambda i: i.write('etc/thing.pem', PRIVATE_KEY), 'thing.pem'),
    'a private key in var/lib': (lambda i: i.write('var/lib/app/k', PRIVATE_KEY), 'var/lib/app/k'),
    'an unowned private key in usr': (lambda i: i.write('usr/share/app/id', PRIVATE_KEY), 'usr/share/app/id'),
    'a lets-encrypt directory with a file': (
        lambda i: i.write('etc/letsencrypt/live/x/cert.pem', 'c'), 'letsencrypt'),
    'a file under ssl/private': (lambda i: i.write('etc/ssl/private/other.key', 'k'), 'ssl/private'),
    'a bridge key': (lambda i: i.write('etc/cuems/power-bridge.key', 'k'), 'power-bridge.key'),
    'a wifi passphrase': (lambda i: i.write('etc/cuems/wifi-passphrase.env', 'P=x'), 'wifi-passphrase'),
    'another authorized key': (
        lambda i: i.write('home/cuems-admin/.ssh/authorized_keys',
                          ORG_KEY + '\nssh-rsa AAAA someone@x\n'), 'authorized_keys'),
    'a configured bridge secret': (
        lambda i: i.write('etc/cuems/power-bridge.conf', 'shelly_password = hunter2\n'), 'shelly_password'),
    'a bridge token': (
        lambda i: i.write('etc/cuems/power-bridge.conf', BRIDGE_DEFAULT + 'shared_token=abc\n'), 'shared_token'),
    'a projector line': (
        lambda i: i.write('etc/cuems/power-bridge.conf', BRIDGE_DEFAULT + 'projector.a = 1,2\n'), 'projector'),
    'another login account': (
        lambda i: i.write('etc/passwd', i.read('etc/passwd') + 'dev:x:1001:1001::/home/dev:/bin/bash\n'), 'dev'),
    'nopasswd all': (
        lambda i: i.write('etc/sudoers.d/x', 'dev ALL=(ALL) NOPASSWD: ALL\n'), 'NOPASSWD'),
    'a root password': (
        lambda i: i.write('etc/shadow', i.read('etc/shadow').replace('root:!:', 'root:$y$abc:')), 'root'),
    'a password on a service account': (
        lambda i: i.write('etc/shadow', i.read('etc/shadow').replace('cuems:!:', 'cuems:$y$abc:')), 'cuems'),
    'a project': (lambda i: i.write('opt/cuems_library/projects/p/x', '1'), 'projects'),
    'media': (lambda i: i.write('opt/cuems_library/media/clip.mov', '1'), 'media'),
    'a journal': (lambda i: i.write('var/log/journal/9/system.journal', 'j'), 'journal'),
    'a lease': (lambda i: i.write('var/lib/dhcp/dhclient.leases', 'lease {}'), 'lease'),
    'a site name in etc': (lambda i: i.write('etc/motd', 'Welcome to VILLANUEVA\n'), 'site name'),
    'a developer home': (lambda i: i.write('home/stagelab/x', '1'), 'home/stagelab'),
    'a git checkout': (lambda i: (i.root / 'opt/app/.git').mkdir(parents=True), '.git'),
    'a development path hook': (
        lambda i: i.write('usr/lib/cuems/lib/python3.11/site-packages/x.pth', '/home/dev/src\n'), 'x.pth'),
    'a shell history': (lambda i: i.write('root/.python_history', 'x'), 'history'),
    'a compiler': (lambda i: i.write('usr/bin/gcc-12', 'elf', owned=True), 'compiler'),
    'an unowned program in usr/local': (lambda i: i.write('usr/local/bin/tool', 'x'), 'usr/local/bin/tool'),
    'an unowned file in etc/cuems': (lambda i: i.write('etc/cuems/hand.conf', 'x'), 'hand.conf'),
    'an unowned file in opt': (lambda i: i.write('opt/thing/bin', 'x'), 'opt/thing/bin'),
    'a trial mark': (
        lambda i: i.write('etc/cuems/image-release', 'IMAGE_ID=x\nTRIAL=yes\n'), 'trial'),
    'a missing arming file': (
        lambda i: (i.root / 'var/lib/cuems/firstboot.armed').unlink(), 'firstboot.armed'),
    'a first-boot state left behind': (
        lambda i: i.write('var/lib/cuems/firstboot.state', '{}'), 'firstboot.state'),
    'a seed left on the efi partition': (
        lambda i: i.write('boot/efi/cuems-seed.txt', 'x'), 'cuems-seed'),
    'a cache of the service account': (
        lambda i: i.write('var/lib/cuems/.cache/mesa_shader_cache/index', 'x'), '.cache'),
    'a separate var': (
        lambda i: i.write('etc/fstab', i.read('etc/fstab') + 'UUID=c /var ext4 defaults 0 2\n'), '/var'),
}


@pytest.mark.parametrize('name', sorted(PLANTS))
def test_each_class_of_the_deny_list_is_reported(sealed, name):
    plant, word = PLANTS[name]
    plant(sealed)
    if name == 'a compiler':
        sealed.dpkg()
    found = failures(sealed)
    assert any(word.lower() in line.lower() for line in found), (name, found)


def test_an_extra_package_is_reported(sealed):
    sealed.dpkg(extra_packages=['nmap'])
    assert any('nmap' in line for line in failures(sealed))


def test_a_half_installed_package_is_reported(sealed):
    status = sealed.read('var/lib/dpkg/status')
    sealed.write('var/lib/dpkg/status',
                 status + 'Package: broken\nStatus: install ok half-configured\nVersion: 1\n\n')
    assert any('broken' in line for line in failures(sealed))


def test_a_packaged_test_key_under_usr_is_not_a_hit(sealed):
    sealed.write('usr/share/lib/testkey', PRIVATE_KEY, owned=True)
    sealed.dpkg()
    assert failures(sealed) == []


def test_ownership_sees_through_merged_usr(sealed):
    """dpkg lists /lib/...; the file is under /usr/lib/..."""
    sealed.write('usr/lib/app/key', PRIVATE_KEY)
    sealed.owned.append('/lib/app/key')
    sealed.link('lib', 'usr/lib')
    sealed.dpkg()
    assert failures(sealed) == []


def test_findings_never_print_a_secret(sealed):
    sealed.write('etc/cuems/power-bridge.conf', 'shelly_password = hunter2\n')
    sealed.write('etc/key.pem', PRIVATE_KEY)
    text = ' '.join(failures(sealed))
    assert 'hunter2' not in text and 'abc\n' not in text


def test_a_link_out_of_the_tree_is_not_read(sealed, outside):
    (outside / 'keep').write_text(PRIVATE_KEY)
    sealed.link('etc/linked', outside / 'keep')
    assert not any('etc/linked' in line and 'private key' in line for line in failures(sealed))


def test_without_site_names_the_check_is_incomplete(sealed):
    levels = {f.level for f in findings(sealed, site_names=None)}
    assert 'UNCHECKED' in levels


def test_exit_codes(sealed, tmp_path, capsys):
    manifest = tmp_path / 'm.json'
    manifest.write_text(json.dumps(manifest_of(sealed)))
    sites = tmp_path / 'sites'
    sites.write_text('Villanueva\n')
    key, uuids = tmp_path / 'org.pub', tmp_path / 'uuids'
    key.write_text(ORG_KEY + '\n')
    uuids.write_text('# none\n')
    run = lambda *extra: check.main(['--root', str(sealed.root), '--manifest', str(manifest), *extra])
    full = ('--site-names', str(sites), '--org-key', str(key), '--deny-uuids', str(uuids))
    assert run(*full) == 0
    assert run() == 3
    sealed.write('etc/hostname', 'x\n')
    assert run(*full) == 1
    manifest.write_text(json.dumps({'generated': ['opt/*'], 'packages': PACKAGES}))
    assert run(*full) == 2
    assert check.main(['--root', '/', '--manifest', str(manifest)]) == 2


# --- the templates -------------------------------------------------------------------

def test_the_templates_carry_only_the_placeholders():
    for name in ('settings.xml', 'network_map.xml'):
        text = (REPO / 'recipe/templates' / name).read_text()
        ET.fromstring(text.encode())
        uuids = {u for u in check.UUID.findall(text)}
        assert uuids == {SENTINEL}
        assert 'REPLACE-WITH-NODE-MAC' in text and 'REPLACE-WITH-NODE-UUID' not in text


# The tree's own guard, one operation at a time: seal's first checks must not be
# the only thing between a link and the host.
@pytest.mark.parametrize('operation', [
    lambda t: t.remove('way/out/keep'), lambda t: t.write('way/out/keep', 'x'),
    lambda t: t.symlink('way/out/keep', '/x'), lambda t: t.path('way/out/keep'),
    lambda t: t.lstat('way/out/keep'), lambda t: list(t.walk('way/out/sub')),
    lambda t: t.empty_directory('way/out/sub'),
])
def test_no_operation_goes_through_a_linked_directory(tmp_path, outside, operation):
    (outside / 'sub').mkdir()
    root = tmp_path / 'tree'
    (root / 'way').mkdir(parents=True)
    (root / 'way/out').symlink_to(outside)
    with pytest.raises(tree_mod.Escapes):
        operation(tree_mod.Tree(root))
    assert (outside / 'keep').read_text() == 'mine'


@pytest.mark.parametrize('rel', ['../keep', '/etc/passwd', 'a/../../keep', ''])
def test_a_path_that_is_not_inside_is_refused(tmp_path, rel):
    with pytest.raises(tree_mod.Escapes):
        tree_mod.Tree(tmp_path).path(rel)


def test_reading_and_asking_never_follow_a_link(tmp_path, outside):
    root = tmp_path / 'tree'
    root.mkdir()
    (root / 'f').symlink_to(outside / 'keep')
    (root / 'd').symlink_to(outside)
    tree = tree_mod.Tree(root)
    assert tree.read('f') is None and not tree.is_file('f') and not tree.is_dir('d')
    assert tree.children('d') == [] and sorted(e for e, _ in tree.walk()) == ['d', 'f']
    tree.empty_directory('d')
    tree.remove('f')
    assert intact(outside)


def test_a_parent_directory_that_links_outside_stops_the_seal(image, outside):
    """var/lib itself, one level above the directories the seal names."""
    import shutil
    (outside / 'cuems').mkdir()
    (outside / 'cuems/firstboot.state').write_text('mine')
    shutil.rmtree(image.root / 'var/lib')
    image.link('var/lib', outside)
    with pytest.raises((seal.Refused, tree_mod.Escapes)):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert (outside / 'cuems/firstboot.state').read_text() == 'mine'
    assert image.exists('etc/ssh/ssh_host_rsa_key')


# --- found by review: things mounted inside the disk -------------------------------

def mountinfo(*points):
    return ''.join(f'{n} 1 0:{n} / {p} rw - x x rw\n' for n, p in enumerate(points, 30))


@pytest.mark.parametrize('below', ['proc', 'tmp', 'var/tmp', 'dev/pts', 'home/x', 'with\\040space'])
def test_seal_refuses_a_disk_with_anything_mounted_inside(image, below):
    """A bind of /tmp or /proc left over from a chroot is not the disk."""
    root = os.path.realpath(image.root)
    tree = tree_mod.Tree(image.root, mountinfo=mountinfo('/', root, f'{root}/{below}'))
    with pytest.raises(seal.Refused, match='mounted'):
        seal.seal_tree(tree)
    assert image.exists('etc/ssh/ssh_host_rsa_key')


def test_the_efi_partition_may_be_mounted(image):
    root = os.path.realpath(image.root)
    seal.seal_tree(tree_mod.Tree(image.root, mountinfo=mountinfo(root, f'{root}/boot/efi')))


def test_a_mount_beside_the_disk_is_not_inside_it(image):
    root = os.path.realpath(image.root)
    seal.seal_tree(tree_mod.Tree(image.root, mountinfo=mountinfo('/proc', root + '-other/proc')))


def test_image_check_does_not_read_a_disk_with_mounts_inside(sealed):
    root = os.path.realpath(sealed.root)
    tree = tree_mod.Tree(sealed.root, mountinfo=mountinfo(f'{root}/proc'))
    report = check.check_tree(tree, MANIFEST, site_names=['x1234'], deny_uuids=[], org_key=ORG_KEY)
    assert [f.level for f in report] == ['FAIL'] and 'mounted' in report[0].reason


def test_without_the_efi_partition_neither_tool_goes_on(image, sealed_copy=None):
    import shutil
    shutil.rmtree(image.root / 'boot/efi/EFI')
    with pytest.raises(seal.Refused, match='EFI'):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert any('EFI' in line for line in failures(image))


# --- found by review: rules that let things through ------------------------------------

REVIEW_PLANTS = {
    'an indented key in yaml': (lambda i: i.write('etc/app.yaml', 'key: |\n  ' + PRIVATE_KEY), 'app.yaml'),
    'a key inside json': (lambda i: i.write('var/lib/app/c.json', json.dumps({'k': PRIVATE_KEY})), 'c.json'),
    'a pgp secret key': (
        lambda i: i.write('etc/gpg.asc', '-----BEGIN PGP ' + 'PRIVATE KEY BLOCK-----\n'), 'gpg.asc'),
    'a key far into a big file': (
        lambda i: i.write('var/lib/app/big', 'x' * 3_000_000 + '\n' + PRIVATE_KEY), 'big'),
    'a key across a read boundary': (
        lambda i: i.write('var/lib/app/edge', 'x' * (check.CHUNK - 10) + PRIVATE_KEY), 'edge'),
    'a site name far into a big file': (
        lambda i: i.write('etc/big.conf', 'x ' * 1_500_000 + 'Villanueva\n'), 'site name'),
    'a template uuid far into a big file': (
        lambda i: i.write('etc/big2.conf', 'x' * 3_000_000 + ' a3811d78-0000-0000-0000-000000000000'),
        'example uuid'),
    'a locked root password': (
        lambda i: i.write('etc/shadow', i.read('etc/shadow').replace('root:!:', 'root:!$y$abc:')), 'root'),
    'a real uuid in an avahi template': (
        lambda i: i.write('usr/share/cuems/cuems.service.master',
                          'uuid=12345678-1234-4123-8123-123456789abc'), 'cuems.service.master'),
    'nopasswd with another tag': (
        lambda i: i.write('etc/sudoers.d/y', 'dev ALL=(ALL) NOPASSWD:SETENV: ALL\n'), 'NOPASSWD'),
    'nopasswd over two lines': (
        lambda i: i.write('etc/sudoers.d/z', 'dev ALL=(ALL) NOPASSWD: \\\n    ALL\n'), 'NOPASSWD'),
    'a pep 660 editable install': (
        lambda i: i.write('usr/lib/p/site-packages/__editable___x_finder.pth',
                          'import __editable___x_finder; __editable___x_finder.install()\n'), 'editable'),
    'a relative path hook': (
        lambda i: i.write('usr/lib/p/site-packages/dev.pth', '../../../home/x/src\n'), 'dev.pth'),
}


@pytest.mark.parametrize('name', sorted(REVIEW_PLANTS))
def test_what_the_review_found_is_reported(sealed, name):
    plant, word = REVIEW_PLANTS[name]
    plant(sealed)
    found = failures(sealed)
    assert any(word.lower() in line.lower() for line in found), (name, found)


@pytest.mark.parametrize('option, kind', [('deny_uuids', 'identity'), ('org_key', 'secret'),
                                          ('site_names', 'client data')])
def test_every_list_not_given_leaves_the_check_incomplete(sealed, option, kind):
    report = findings(sealed, **{option: None})
    assert any(f.level == 'UNCHECKED' and f.kind == kind for f in report)


def test_the_key_on_the_disk_cannot_vouch_for_itself(sealed):
    dev = 'ssh-ed25519 AAAAdevelopersOwnKey dev@x'
    sealed.write('etc/cuems/ssh/cuems-org.pub', ORG_KEY + '\n' + dev + '\n')
    sealed.write('home/cuems-admin/.ssh/authorized_keys', dev + '\n')
    assert any('authorized_keys' in line for line in failures(sealed))


def test_a_short_site_name_is_not_dropped_in_silence(sealed):
    report = findings(sealed, site_names=['Villanueva', 'Ab'])
    assert any(f.level == 'UNCHECKED' and 'short' in f.reason for f in report)


@pytest.mark.parametrize('entry', [
    'opt/*', {'path': 'opt/*'}, {'writer': 'x'}, {'path': '/opt/x', 'writer': 'x'}])
def test_a_manifest_in_another_shape_is_refused(sealed, entry):
    with pytest.raises(ValueError):
        check.check_tree(tree_mod.Tree(sealed.root), {'generated': [entry], 'packages': PACKAGES})


def test_a_star_in_the_manifest_does_not_cross_directories(sealed):
    manifest = dict(manifest_of(sealed), generated=MANIFEST['generated'] + [
        {'path': 'opt/*', 'writer': 'x'}])
    sealed.write('opt/one', 'x')
    sealed.write('opt/deep/er/two', 'x')
    report = check.check_tree(tree_mod.Tree(sealed.root), manifest, site_names=['Villanueva'],
                              deny_uuids=[], org_key=ORG_KEY)
    paths = [f.path for f in report if f.kind == 'ownership']
    assert paths == ['/opt/deep/er/two']


@pytest.mark.parametrize('package', ['cloud-guest-utils', 'gdisk', 'isc-dhcp-client', 'openssh-server'])
def test_a_disk_without_what_the_first_boot_needs_fails(sealed, package):
    sealed.write('var/lib/dpkg/status', sealed.read('var/lib/dpkg/status').replace(
        f'Package: {package}\n', f'Package: x-{package}\n'))
    assert any(package in line and 'first boot' in line for line in failures(sealed))


@pytest.mark.parametrize('driver, platform', [('iHD', 'N97'), ('radeonsi', 'FP530')])
def test_a_disk_without_a_platforms_video_driver_fails(sealed, driver, platform):
    (sealed.root / f'usr/lib/x86_64-linux-gnu/dri/{driver}_drv_video.so').unlink()
    lines = failures(sealed)
    assert any('VA-API' in line and platform in line for line in lines)
    assert sum('VA-API' in line for line in lines) == 1


def test_a_video_driver_that_is_a_link_is_not_taken_for_the_driver(sealed, outside):
    rel = 'usr/lib/x86_64-linux-gnu/dri/radeonsi_drv_video.so'
    (sealed.root / rel).unlink()
    sealed.link(rel, outside)
    assert any('VA-API' in line and 'FP530' in line for line in failures(sealed))


def test_the_manifest_locks_a_video_driver_for_every_platform():
    """The drivers come only from the manifest: libva2 merely recommends them."""
    manifest = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    assert {'va-driver-all', 'vainfo'} <= set(manifest['debian'])
    for package in ('va-driver-all', 'intel-media-va-driver', 'mesa-va-drivers', 'vainfo'):
        assert package in manifest['packages'], package


def test_the_manifest_brings_what_cuems_displays_on_calls():
    """cuems-common's cuems-displays-on calls curl and jq (the projector power-on at boot);
    cuems-common only recommends them, so the image installs them on purpose."""
    manifest = json.loads((REPO / 'images/base-bookworm-trial.json').read_text())
    assert {'curl', 'jq'} <= set(manifest['debian'])
    assert {'curl', 'jq', 'libjq1', 'libonig5'} <= set(manifest['packages'])


def test_another_cuems_utils_than_the_templates_is_refused_by_both(image):
    image.write('var/lib/dpkg/status', image.read('var/lib/dpkg/status').replace(
        'Version: 0.1.0rc18', 'Version: 0.2.0'))
    with pytest.raises(seal.Refused, match='cuems-utils'):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert any('cuems-utils' in line and 'template' in line for line in failures(image))


def test_a_link_where_a_check_expects_a_directory_is_reported_not_a_crash(sealed, outside):
    import shutil
    shutil.rmtree(sealed.root / 'var/lib/dbus')
    sealed.link('var/lib/dbus', outside)
    assert any('symbolic link' in line for line in failures(sealed))


# --- found by review: seal must not take away what services need -----------------------

def test_log_directories_stay_and_their_files_go(image):
    image.write('var/log/chrony/measurements.log', 'x')
    image.write('var/log/exim4/mainlog', 'x')
    seal.seal_tree(tree_mod.Tree(image.root))
    for name in ('chrony', 'exim4', 'apt', 'journal'):
        assert (image.root / 'var/log' / name).is_dir(), name
    assert not [p for p in (image.root / 'var/log').rglob('*') if not p.is_dir()]
    assert list((image.root / 'var/log/journal').iterdir()) == []


def test_histories_go_from_every_account_home(image):
    image.write('etc/passwd', image.read('etc/passwd'))
    image.write('var/lib/cuems/.python_history', 'x')
    image.write('var/lib/cuems/.mysql_history', 'x')
    seal.seal_tree(tree_mod.Tree(image.root))
    assert not image.exists('var/lib/cuems/.python_history')
    assert not image.exists('var/lib/cuems/.mysql_history')


def test_seal_removes_the_installs_way_in(image):
    """The install gets in as root with the org key and leaves its files there."""
    image.write('root/.ssh/authorized_keys', ORG_KEY + '\n')
    image.write('root/.ssh/known_hosts', 'x\n')
    image.write('root/recipe/install.log', 'x\n')
    image.write('root/recipe/debs/a.deb', 'x\n')
    image.write('etc/cuems-build-box', 'a1' * 16)
    seal.seal_tree(tree_mod.Tree(image.root))
    assert not image.exists('root/.ssh/authorized_keys') and not image.exists('root/.ssh/known_hosts')
    assert not [p for p in (image.root / 'root/recipe').rglob('*') if not p.is_dir()]
    assert not image.exists('etc/cuems-build-box')
    assert image.exists('home/cuems-admin/.ssh/authorized_keys')


# --- second review ------------------------------------------------------------

def test_mounts_that_cannot_be_read_refuse_before_anything_changes(image, monkeypatch, capsys):
    def unreadable(self):
        raise PermissionError('/proc/self/mountinfo')
    monkeypatch.setattr(seal.imagetree.Tree, 'mounted_inside', unreadable)
    monkeypatch.setattr(seal, 'refuse_running_system', lambda root: None)
    assert seal.main(['--root', str(image.root)]) == 2
    assert 'nothing changed' in capsys.readouterr().err
    assert image.exists('etc/ssh/ssh_host_rsa_key')


@pytest.mark.parametrize('release', ['IMAGE_ID=base-bookworm-20260101.2\n',
                                     'IMAGE_ID=base-bookworm-20260101.1x\n', 'IMAGE_ID=\n'])
def test_the_disk_must_be_the_image_of_the_manifest(sealed, release):
    sealed.write('etc/cuems/image-release', release)
    assert any('etc/cuems/image-release' in f and 'IMAGE_ID' in f for f in failures(sealed))


def test_a_manifest_without_a_dated_id_passes_no_disk(sealed, monkeypatch):
    monkeypatch.setitem(MANIFEST, 'id', 'base-test-1')
    sealed.write('etc/cuems/image-release', 'IMAGE_ID=base-test-1\n')
    assert any('base-bookworm-<YYYYMMDD>.<n>' in f for f in failures(sealed))


def test_a_disk_without_the_removable_loader_is_refused(sealed):
    (sealed.root / 'boot/efi/EFI/BOOT/BOOTX64.EFI').unlink()
    assert any('BOOTX64.EFI' in f for f in failures(sealed))


@pytest.mark.parametrize('rel', ['etc/x.conf', 'var/lib/cuems/db', 'opt/cuems_library/p.db',
                                 'root/notes', 'home/cuems-admin/notes',
                                 'var/log/cuems/x.log', 'var/cache/x', 'var/spool/x',
                                 'tmp/x', 'boot/efi/notes'])
def test_a_refused_uuid_is_found_wherever_a_box_keeps_state(sealed, rel):
    denied = '99999999-8888-4777-8666-555555555555'
    sealed.write(rel, f'node = {denied.upper()}\n')
    assert any(rel in f and 'list to refuse' in f for f in failures(sealed))


def test_a_disk_with_a_boxs_tpm_identity_is_refused(sealed):
    sealed.write('var/lib/cuems/tpm.json', '{}\n')
    assert any('var/lib/cuems/tpm.json' in f for f in failures(sealed))


def test_the_build_boxs_fingerprint_left_on_the_login_screen_is_refused(sealed):
    sealed.write('etc/issue.d/cuems-build-box.issue', '256 SHA256:abc\n')
    assert any('etc/issue.d/cuems-build-box.issue' in f for f in failures(sealed))


def test_an_old_password_in_the_account_backup_is_refused(sealed):
    sealed.write('etc/shadow-', 'root:$y$j9T$typedAtTheInstaller:1::::::\n')
    found = [f for f in failures(sealed) if 'etc/shadow-' in f]
    assert found and 'typedAtTheInstaller' not in found[0]


def test_another_systems_loader_on_the_efi_partition_is_refused(sealed):
    sealed.write('boot/efi/EFI/ubuntu/shimx64.efi', 'old')
    assert any('boot/efi/EFI/ubuntu' in f for f in failures(sealed))


def test_debians_own_loader_folders_pass(sealed):
    sealed.write('boot/efi/EFI/debian/grub.cfg', 'cfg')
    sealed.write('boot/efi/EFI/BOOT/fbx64.efi', 'x')
    assert failures(sealed) == []


@pytest.mark.parametrize('rel', ['usr/share/mime/magic', 'usr/share/mime/mime.cache'])
def test_the_mime_database_naming_a_key_header_is_not_a_key(sealed, rel):
    """It holds the first line of a PGP key, to tell what a file is."""
    sealed.write(rel, 'x\n-----BEGIN PGP ' + 'PRIVATE KEY BLOCK-----\nmore\n')
    assert failures(sealed) == []


def test_a_real_key_elsewhere_under_the_mime_folder_is_still_found(sealed):
    sealed.write('usr/share/mime/packages/x.xml', PRIVATE_KEY)
    assert any('usr/share/mime/packages/x.xml' in f for f in failures(sealed))


def test_base_files_man_link_passes_and_any_other_does_not(sealed):
    sealed.link('usr/local/man', 'share/man')
    assert failures(sealed) == []
    (sealed.root / 'usr/local/man').unlink()
    sealed.link('usr/local/man', '/root')
    assert any('usr/local/man' in f for f in failures(sealed))


@pytest.mark.parametrize('rel', ['usr/share/mime/magic', 'usr/share/mime/mime.cache'])
def test_any_other_key_in_those_two_files_is_still_found(sealed, rel):
    sealed.write(rel, '-----BEGIN PGP ' + 'PRIVATE KEY BLOCK-----\n' + PRIVATE_KEY)
    assert any(rel in f and 'private key' in f for f in failures(sealed))


# --- the library a fresh install has ------------------------------------------------

# What cuems-utils makes when a service starts, as listed on a box.
FOLDERS = ['projects', 'media/thumbnails', 'media/waveforms', 'trash/projects',
           'trash/media/thumbnails', 'trash/media/waveforms']


def with_folders(image):
    for rel in FOLDERS:
        (image.root / 'opt/cuems_library' / rel).mkdir(parents=True, exist_ok=True)


def test_the_empty_folders_the_services_make_do_not_make_it_a_box_in_use(image):
    with_folders(image)
    seal.seal_tree(tree_mod.Tree(image.root))
    image.dpkg()
    for rel in FOLDERS:
        assert (image.root / 'opt/cuems_library' / rel).is_dir(), rel
    assert failures(image) == []


@pytest.mark.parametrize('rel', ['projects/show/script.xml', 'media/clip.mov',
                                 'media/waveforms/clip.dat', 'trash/projects/old/script.xml',
                                 'trash/media/old.wav'])
def test_a_file_anywhere_in_the_library_still_refuses(image, rel):
    with_folders(image)
    image.write(f'opt/cuems_library/{rel}', 'x')
    with pytest.raises(seal.Refused, match=rel.split('/')[0]):
        seal.seal_tree(tree_mod.Tree(image.root))
    assert image.exists('etc/ssh/ssh_host_rsa_key') and image.exists(f'opt/cuems_library/{rel}')


def test_a_link_in_the_library_refuses_too(image):
    with_folders(image)
    image.link('opt/cuems_library/media/elsewhere', '/mnt/other')
    with pytest.raises(seal.Refused, match='media'):
        seal.seal_tree(tree_mod.Tree(image.root))


def test_the_editors_database_does_not_go_into_the_image(image):
    """It is made at the editor's first start, with this box's records."""
    with_folders(image)
    for name in ('project-manager.db', 'project-manager.db-wal', 'project-manager.db-shm'):
        image.write(f'opt/cuems_library/{name}', 'db')
    seal.seal_tree(tree_mod.Tree(image.root))
    assert not [p for p in (image.root / 'opt/cuems_library').iterdir() if p.is_file()]


def test_any_other_file_in_the_librarys_root_stays_for_the_check_to_say(image):
    with_folders(image)
    image.write('opt/cuems_library/notes.txt', 'x')
    seal.seal_tree(tree_mod.Tree(image.root))
    image.dpkg()
    assert any('opt/cuems_library/notes.txt' in f for f in failures(image))


# --- Companion ---------------------------------------------------------------------

def test_seal_takes_companions_identity_and_settings_and_keeps_its_folder(sealed):
    """machid is random, made at its first start: kept, every box would have the same."""
    assert not sealed.exists('var/lib/companion/machid')
    assert not sealed.exists('var/lib/companion/v4.3')
    assert (sealed.root / 'var/lib/companion').is_dir()
    assert sealed.exists('opt/companion/companion-x64/companion_headless.sh')


def test_the_pinned_companion_passes_although_no_package_owns_it(sealed):
    assert failures(sealed) == []


@pytest.mark.parametrize('spoil', [
    lambda i: i.write('opt/companion/companion-x64/resources/main.js', 'changed'),
    lambda i: i.write('opt/companion/companion-x64/extra.js', 'x'),
    lambda i: (i.root / 'opt/companion/companion-x64/lib.so').unlink(),
    lambda i: (i.root / 'opt/companion/companion-x64/companion_headless.sh').chmod(0o644)],
    ids=['changed', 'added', 'missing', 'mode'])
def test_a_companion_that_is_not_the_pinned_one_is_refused(sealed, spoil):
    spoil(sealed)
    found = failures(sealed)
    assert any('/opt/companion' in f and 'pinned' in f for f in found), found


def test_a_companion_the_manifest_does_not_name_is_refused(sealed):
    assert any('/opt/companion/' in f and 'ownership' in f
               for f in failures(sealed, manifest=MANIFEST))


def test_a_disk_without_the_companion_of_the_manifest_is_refused(sealed):
    shutil.rmtree(sealed.root / 'opt/companion')
    assert any('/opt/companion' in f for f in failures(sealed))


def test_a_companion_that_would_not_start_is_refused(sealed):
    (sealed.root / 'etc/systemd/system/multi-user.target.wants/companion.service').unlink()
    assert any('companion.service' in f for f in failures(sealed))


def test_companions_settings_left_on_the_disk_are_refused(sealed):
    sealed.write('var/lib/companion/machid', 'one-box-only')
    assert any('/var/lib/companion' in f for f in failures(sealed))


def test_the_tree_checksum_names_what_is_there_and_only_that(tmp_path):
    (tmp_path / 'a/d').mkdir(parents=True)
    (tmp_path / 'a/d/f').write_text('1')
    tree = tree_mod.Tree(tmp_path)
    first = tree_mod.tree_digest(tree, 'a')
    assert len(first) == 64 and first == tree_mod.tree_digest(tree, 'a')
    (tmp_path / 'a/d/f').rename(tmp_path / 'a/d/g')
    assert tree_mod.tree_digest(tree, 'a') != first

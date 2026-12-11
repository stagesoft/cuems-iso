# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""A mounted disk as a file tree that nothing can step out of.

`seal` removes files and `image-check` reads them, both as root, on a disk that
is not the running system. A symbolic link inside that disk may point anywhere
- an absolute one means a path of the disk, but the kernel would follow it on the
host. So every path goes through here:

- no directory on the way may be a symbolic link;
- a link at the end of a path is only ever removed or replaced, never followed.

A link is not the only way out: a file system mounted inside the disk (a bind of
/proc or /tmp left over from a chroot) is not the disk either. Both tools refuse
to go on while anything but the EFI partition is mounted inside.
"""

import hashlib
import os
import pathlib
import re
import stat

# The one file system that belongs to the disk and is mounted inside it.
EFI = 'boot/efi'
# The cuems-utils release whose settings template the recipe carries.
TEMPLATE_UTILS = '0.1.0rc18'
# What the Companion installer unpacks, and where Companion keeps its identity and settings.
COMPANION = 'opt/companion'
COMPANION_STATE = 'var/lib/companion'
HISTORY = re.compile(r'^\.(bash|zsh|python|sqlite|mysql|psql|node_repl)_history$'
                     r'|^\.lesshst$|^\.viminfo$|^\.wget-hsts$'
                     # sudo's note that someone of the sudo group has used it.
                     r'|^\.sudo_as_admin_successful$')


class Escapes(Exception):
    """A path goes through a symbolic link: following it could leave the tree."""


def mount_points(mountinfo):
    """The mount points of /proc/self/mountinfo, with its octal escapes undone."""
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) > 4:
            yield re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), fields[4])


class Tree:
    def __init__(self, root, mountinfo=None):
        self.root = pathlib.Path(os.path.realpath(root))
        self.mountinfo = mountinfo

    def mounted_inside(self):
        """What is mounted below the root, the EFI partition aside."""
        text = self.mountinfo
        if text is None:
            # Not knowing is not the same as nothing: let the error through.
            with open('/proc/self/mountinfo') as f:
                text = f.read()
        prefix = str(self.root).rstrip('/') + '/'
        inside = {point[len(prefix):] for point in mount_points(text) if point.startswith(prefix)}
        return sorted(inside - {EFI})

    def chunks(self, rel, size, overlap):
        """The text of a regular file in pieces that share their edges."""
        if not self.is_file(rel):
            return
        tail = b''
        with open(self.path(rel), 'rb') as f:
            while True:
                data = f.read(size)
                if not data:
                    return
                block = tail + data
                yield block.decode(errors='replace')
                tail = block[-overlap:]

    def packages(self):
        """name -> (status, version), from the package database of the disk."""
        found = {}
        for block in (self.read('var/lib/dpkg/status') or '').split('\n\n'):
            fields = dict(re.findall(r'^(Package|Status|Version): (.*)$', block, re.M))
            if 'Package' in fields:
                found[fields['Package']] = (fields.get('Status', ''), fields.get('Version', ''))
        return found

    def path(self, rel):
        """The host path of rel. Its parent directories must be real ones."""
        parts = pathlib.PurePosixPath(rel).parts
        if not parts or parts[0] == '/' or '..' in parts:
            raise Escapes(f'not a path inside the tree: {rel}')
        current = self.root
        for part in parts[:-1]:
            current = current / part
            if current.is_symlink():
                raise Escapes(f'{current.relative_to(self.root)} is a symbolic link: '
                              f'{rel} is not followed')
        return current / parts[-1]

    def lstat(self, rel):
        try:
            return os.lstat(self.path(rel))
        except (FileNotFoundError, NotADirectoryError):
            return None

    def exists(self, rel):
        return self.lstat(rel) is not None

    def is_file(self, rel):
        """A regular file; a link, even to a file, is not."""
        info = self.lstat(rel)
        return bool(info) and stat.S_ISREG(info.st_mode)

    def is_dir(self, rel):
        info = self.lstat(rel)
        return bool(info) and stat.S_ISDIR(info.st_mode)

    def read(self, rel, limit=None):
        """The text of a regular file, or None. Links are not read."""
        try:
            if not self.is_file(rel):
                return None
            with open(self.path(rel), 'rb') as f:
                data = f.read(limit) if limit else f.read()
        except (Escapes, OSError):
            return None
        return data.decode(errors='replace')

    def write(self, rel, text, mode=0o644):
        """Replace whatever is at rel with a regular file."""
        path = self.path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        keep = None
        info = self.lstat(rel)
        if info and stat.S_ISREG(info.st_mode):
            keep = info
        tmp = self.path(rel + '.seal-tmp')
        self.remove(rel + '.seal-tmp')
        with open(tmp, 'x') as f:
            f.write(text)
        os.chmod(tmp, stat.S_IMODE(keep.st_mode) if keep else mode)
        if keep and os.geteuid() == 0:
            os.chown(tmp, keep.st_uid, keep.st_gid)
        os.replace(tmp, path)

    def symlink(self, rel, target):
        self.remove(rel)
        path = self.path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)

    def remove(self, rel):
        """Remove one file or link. Never a directory."""
        info = self.lstat(rel)
        if info is None:
            return False
        if stat.S_ISDIR(info.st_mode):
            raise IsADirectoryError(rel)
        os.unlink(self.path(rel))
        return True

    def children(self, rel):
        """The names in a real directory, sorted; nothing for anything else."""
        if not self.is_dir(rel):
            return []
        return sorted(os.listdir(self.path(rel)))

    def walk(self, rel=''):
        """(relative path, lstat) of everything under rel, links not followed."""
        top = self.root if not rel else self.path(rel)
        if rel and not self.is_dir(rel):
            return
        device = os.lstat(self.root).st_dev
        for folder, dirs, files in os.walk(top, followlinks=False):
            base = pathlib.Path(folder).relative_to(self.root)
            if os.lstat(folder).st_dev != device and not (base.as_posix() + '/').startswith(EFI + '/'):
                raise Escapes(f'{base} is another file system: it is not part of the disk')
            for name in sorted(dirs) + sorted(files):
                entry = (base / name).as_posix()
                try:
                    yield entry, os.lstat(self.root / entry)
                except FileNotFoundError:
                    continue

    def empty_directory(self, rel, keep=()):
        """Remove everything inside a directory; the directory itself stays."""
        entries = sorted((e for e, _ in self.walk(rel)), key=lambda e: e.count('/'), reverse=True)
        for entry in entries:
            if os.path.basename(entry) in keep:
                continue
            info = self.lstat(entry)
            if info is None:
                continue
            if stat.S_ISDIR(info.st_mode):
                if not self.children(entry):
                    os.rmdir(self.path(entry))
            else:
                self.remove(entry)


def tree_digest(tree, rel):
    """One sha256 for every file and link under rel: its path, mode and content.

    Folders count only through what is in them. The owner is not in it: whoever
    unpacks a bundle to compute it is not root.
    """
    total = hashlib.sha256()
    for entry, info in sorted(tree.walk(rel), key=lambda e: e[0]):
        if stat.S_ISDIR(info.st_mode):
            continue
        if stat.S_ISLNK(info.st_mode):
            what = 'link ' + os.readlink(tree.path(entry))
        elif stat.S_ISREG(info.st_mode):
            digest = hashlib.sha256()
            with open(tree.path(entry), 'rb') as f:
                for block in iter(lambda: f.read(1 << 20), b''):
                    digest.update(block)
            what = f'{stat.S_IMODE(info.st_mode):o} {digest.hexdigest()}'
        else:
            what = 'special'
        total.update(f'{entry}\0{what}\n'.encode(errors='surrogateescape'))
    return total.hexdigest()

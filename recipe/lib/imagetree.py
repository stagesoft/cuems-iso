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
"""

import os
import pathlib
import stat


class Escapes(Exception):
    """A path goes through a symbolic link: following it could leave the tree."""


class Tree:
    def __init__(self, root):
        self.root = pathlib.Path(os.path.realpath(root))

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
        for folder, dirs, files in os.walk(top, followlinks=False):
            base = pathlib.Path(folder).relative_to(self.root)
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

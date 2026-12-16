# SPDX-FileCopyrightText: 2026 Stagelab Coop SCCL
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileContributor: Ion Reguera <ion@stagelab.coop>

"""The manifest of an image: what goes in, and what is still missing.

Its words end up in commands run as root on the build box, so every one of them
is checked for its shape before anything uses it.
"""

import re

NAME = re.compile(r'[a-z0-9][a-z0-9+.-]*')
IMAGE_ID = re.compile(r'[a-z0-9][a-z0-9.-]*')
FILE = re.compile(r'[A-Za-z0-9][A-Za-z0-9+.~_-]*\.deb')
BUNDLE = re.compile(r'[A-Za-z0-9][A-Za-z0-9+.~_-]*\.tar\.gz')
SHA256 = re.compile(r'[0-9a-f]{64}')
VERSION = re.compile(r'[0-9][A-Za-z0-9.+~:-]*')
SNAPSHOT = re.compile(r'\d{8}T\d{6}Z')
# A kernel with its ABI in the name: the recipe removes every other kernel, and a metapackage
# (linux-image-amd64) would go with the kernel it depends on.
KERNEL_NAME = re.compile(r'linux-image-\d[a-z0-9+.-]*')
# The build box carries a mark with this shape, made for one build.
TOKEN = re.compile(r'[0-9a-f]{32}')
TOKEN_FILE = 'etc/cuems-build-box'
DATED_ID = re.compile(r'base-bookworm-\d{8}\.\d+')
# released: what the plan allows in an image. testing and trial: rigs only.
SOURCES = ('released', 'testing', 'trial')
# Where a kernel that the image's snapshot no longer has may come from (plan, D3).
KERNEL_ARCHIVES = ('debian', 'debian-security')


def _need(condition, what):
    if not condition:
        raise ValueError(f'manifest: {what}')


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def validate(data):
    _need(isinstance(data, dict), 'not an object')
    _need(_matches(IMAGE_ID, data.get('id')), '"id" must be a plain name')
    debian = data.get('debian')
    _need(isinstance(debian, list) and all(_matches(NAME, n) for n in debian),
          '"debian" must be a list of package names')
    _need(data.get('snapshot') is None or _matches(SNAPSHOT, data['snapshot']),
          '"snapshot" is a snapshot.debian.org time such as 20260101T000000Z, or null')
    kernel = data.get('kernel')
    if isinstance(kernel, dict):
        # The fleet's kernel, which the image's snapshot may no longer carry: its exact
        # version, from the snapshot and archive that do (plan, D3).
        for key, pattern in (('package', KERNEL_NAME), ('version', VERSION), ('snapshot', SNAPSHOT)):
            _need(_matches(pattern, kernel.get(key)), f'bad "{key}" in "kernel"')
        _need(kernel.get('archive') in KERNEL_ARCHIVES,
              f'the "archive" of "kernel" is one of {KERNEL_ARCHIVES}')
        _need(set(kernel) == {'package', 'version', 'snapshot', 'archive'},
              '"kernel" has package, version, snapshot and archive, nothing else')
    else:
        _need(kernel is None or _matches(KERNEL_NAME, kernel),
              '"kernel" is a kernel package with its ABI in the name (not a metapackage), '
              'an object with its own snapshot, or null')
    debconf = data.get('debconf', [])
    _need(isinstance(debconf, list) and all(
        isinstance(l, str) and '\n' not in l and len(l.split()) >= 3 for l in debconf),
        '"debconf" lines are "package question type value"')
    local = data.get('local')
    _need(isinstance(local, list) and local, '"local" must list the local packages')
    for entry in local:
        _need(isinstance(entry, dict), 'a "local" entry is not an object')
        for key, pattern in (('package', NAME), ('version', VERSION), ('file', FILE),
                             ('sha256', SHA256)):
            _need(_matches(pattern, entry.get(key)), f'bad "{key}" in {entry.get("package")}')
        _need(entry.get('from') in SOURCES, f'"from" of {entry["package"]} is one of {SOURCES}')
    names = [e['package'] for e in local]
    _need(len(names) == len(set(names)), 'a local package is listed twice')
    # The one thing in an image that is no package (plan, D22), pinned twice: the bundle
    # that is installed and the files it leaves in /opt/companion (imagetree.tree_digest).
    companion = data.get('companion')
    if companion is not None:
        _need(isinstance(companion, dict), '"companion" is not an object')
        for key, pattern in (('version', VERSION), ('file', BUNDLE), ('sha256', SHA256),
                             ('tree_sha256', SHA256)):
            _need(_matches(pattern, companion.get(key)), f'bad "{key}" in "companion"')
    gaps = data.get('gaps', [])
    _need(isinstance(gaps, list) and all(isinstance(g, dict) and g.get('id') and g.get('what')
                                         for g in gaps), '"gaps" entries need "id" and "what"')


def kernel_package(data):
    """The name of the manifest's kernel package, or None."""
    kernel = data.get('kernel')
    return kernel.get('package') if isinstance(kernel, dict) else kernel


def not_capturable(data):
    """Why an install of this manifest must not be captured. Empty: it may be."""
    reasons = [f'gap "{g["id"]}": {g["what"]}' for g in data.get('gaps', [])]
    if not DATED_ID.fullmatch(data.get('id', '')):
        reasons.append('the image id of an image to capture is base-bookworm-<YYYYMMDD>.<n>')
    if not data.get('kernel'):
        reasons.append('no kernel is named')
    if not data.get('snapshot'):
        reasons.append('no apt snapshot is named')
    if not data.get('companion'):
        reasons.append('no Companion is named: every image has it installed')
    reasons += [f'{e["package"]} {e["version"]} comes from {e["from"]}, not from a release'
                for e in data.get('local', []) if e['from'] != 'released']
    return reasons

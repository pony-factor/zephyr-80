#!/usr/bin/env python3
"""Apply imported configuration patches to the workspace's ZMK checkout."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def apply_config_patches(workspace: Path) -> None:
    support = workspace / 'config' / 'support'
    if support.is_symlink():
        raise RuntimeError(f'Refusing symbolic link: {support}')
    patches = sorted(support.glob('*.patch'))
    if not patches:
        return
    for patch in patches:
        if patch.is_symlink() or not patch.is_file():
            raise RuntimeError(f'Expected a regular patch file: {patch}')
    command = ['git', '-C', str(workspace / 'zmk')]
    # Stage a snapshot of the current source (including shared RGB changes) in
    # a temporary index. Never modify the checkout or its index on patch failure.
    with tempfile.TemporaryDirectory(prefix='glove80-config-patches-') as temporary:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temporary) / 'index'))

        def git(*args, check=True):
            return subprocess.run([*command, *args], env=env, check=check, capture_output=True)

        git('read-tree', 'HEAD')
        git('add', '-A')
        original = git('write-tree').stdout.decode().strip()
        # Recognize an already-applied prefix in reverse dependency order.
        # A later patch can change the context needed to reverse an earlier one.
        for applied in range(len(patches), -1, -1):
            git('read-tree', original)
            if all(git('apply', '--cached', '--reverse', '--', str(patch), check=False).returncode == 0
                   for patch in reversed(patches[:applied])):
                break
        git('read-tree', original)
        for patch in patches[applied:]:
            result = git('apply', '--cached', '--', str(patch), check=False)
            if result.returncode:
                raise RuntimeError(f'Imported ZMK patch {patch.name} does not match this checkout.\n'
                                   + result.stderr.decode(errors='replace'))
        updated = git('write-tree').stdout.decode().strip()
        if updated != original:
            diff = git('diff', '--binary', '--no-ext-diff', '--no-renames', original, updated).stdout
            subprocess.run([*command, 'apply', '--check', '-'], input=diff, check=True)
            subprocess.run([*command, 'apply', '-'], input=diff, check=True)
        for patch in patches[:applied]:
            print(f'Imported ZMK patch already applied: {patch.name}', flush=True)
        for patch in patches[applied:]:
            print(f'Applied imported ZMK patch: {patch.name}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    arguments = parser.parse_args()
    try:
        apply_config_patches(arguments.workspace.resolve())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, str(error) + '\n')

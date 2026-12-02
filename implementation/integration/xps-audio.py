#!/usr/bin/env python3
"""Stage the XPS 9520 LV2 bundle; audio routing is deliberately unavailable."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

FILES = ('xps9520.so', 'manifest.ttl', 'xps9520.ttl')
BLOCK = ('Enable refused: speakers and headphones share one physical route; no isolated '
         'speaker endpoint has been verified. Establish and validate a fail-closed '
         'speaker-only route before activation (see integration/ROUTING-INVESTIGATION.md).')


def platform_check(sysroot=Path('/sys')):
    def read(path):
        return path.read_text().strip()
    try:
        dmi = sysroot / 'class/dmi/id'
        if read(dmi / 'sys_vendor') != 'Dell Inc.' or read(dmi / 'product_name') != 'XPS 15 9520':
            return False, 'DMI is not Dell Inc. XPS 15 9520'
        for dev in (sysroot / 'bus/pci/devices').iterdir():
            try:
                if tuple(read(dev / n).lower() for n in ('vendor', 'device', 'subsystem_vendor', 'subsystem_device')) == ('0x8086', '0x51c8', '0x1028', '0x0b19'):
                    return True, 'DMI and PCI/subsystem match; codec not independently verified'
            except OSError:
                continue
        return False, 'required Intel audio PCI device and Dell subsystem not found'
    except OSError as exc:
        return False, 'hardware identity unavailable: ' + str(exc)


def data_root():
    value = os.environ.get('XDG_DATA_HOME')
    if value and not os.path.isabs(value):
        raise ValueError('XDG_DATA_HOME must be absolute')
    return Path(value) if value else Path.home() / '.local/share'


def stage(build, root):
    source = Path(build) / 'xps9520.lv2'
    for name in FILES:
        if not (source / name).is_file() or (source / name).is_symlink():
            raise ValueError('missing regular build artifact: ' + str(source / name))
    root.mkdir(parents=True, exist_ok=True)
    target = root / 'xps9520-staged.lv2'
    if target.is_symlink() or (target.exists() and not (target / '.xps-audio-owned').is_file()):
        raise ValueError('staging target is not owned by xps-audio: ' + str(target))
    temp = Path(tempfile.mkdtemp(prefix='.xps-audio-', dir=root))
    backup = None
    try:
        for name in FILES:
            shutil.copyfile(source / name, temp / name)
        (temp / '.xps-audio-owned').write_text('xps-audio staged bundle\n')
        if target.exists():
            backup = Path(tempfile.mkdtemp(prefix='.xps-audio-backup-', dir=root))
            backup.rmdir()
            target.rename(backup)
        try:
            temp.rename(target)
        except BaseException:
            if backup is not None:
                backup.rename(target)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    return target


def inspect_graph(raw):
    graph = json.loads(raw)
    if not isinstance(graph, list):
        raise ValueError('pw-dump did not return a list')
    nodes = []
    for obj in graph:
        if not isinstance(obj, dict) or obj.get('type') != 'PipeWire:Interface:Node':
            continue
        props = (obj.get('info') or {}).get('props') or {}
        nodes.append(str(props.get('node.name', '(unnamed)')))
    return nodes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='verb', required=True)
    for verb in ('install', 'update'):
        p = sub.add_parser(verb)
        p.add_argument('--build', required=True, help='directory passed to make BUILD=... all')
    for verb in ('enable', 'disable', 'status', 'uninstall', 'doctor'):
        sub.add_parser(verb)
    args = parser.parse_args(argv)
    if args.verb == 'enable':
        print(BLOCK, file=sys.stderr)
        return 1
    if args.verb == 'disable':
        print('Disabled: this tool creates no persistent enabled state. Normal audio is unchanged.')
        return 0
    try:
        root = data_root() / 'xps-audio'
        target = root / 'xps9520-staged.lv2'
        if args.verb in ('install', 'update'):
            ok, reason = platform_check()
            if not ok:
                raise ValueError('unsupported platform: ' + reason)
            print('Staged:', stage(args.build, root))
            print('Not enabled. ' + reason)
        elif args.verb == 'uninstall':
            if target.is_symlink() or (target.exists() and not (target / '.xps-audio-owned').is_file()):
                raise ValueError('refusing to remove unowned staging target')
            if target.exists():
                shutil.rmtree(target)
            print('Owned staged bundle removed if present; user configuration unchanged.')
        elif args.verb == 'status':
            print('Staged:', target.is_dir() and not target.is_symlink() and (target / '.xps-audio-owned').is_file())
            print('Enabled: no. ' + BLOCK)
        else:
            ok, reason = platform_check()
            print('Hardware:', reason)
            print(BLOCK)
            try:
                result = subprocess.run(['pw-dump'], capture_output=True, text=True, check=True, timeout=10)
                nodes = inspect_graph(result.stdout)
                print('Logical PipeWire nodes:', ', '.join(nodes) or '(none)')
                print('EasyEffects node observed:', any('easyeffects' in n.lower() for n in nodes))
                print('Logical nodes do not establish an isolated physical route.')
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                print('PipeWire inspection unavailable:', exc)
        return 0
    except (OSError, ValueError) as exc:
        print('xps-audio:', exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

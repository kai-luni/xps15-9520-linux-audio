#!/usr/bin/env python3
"""Install, enable and disable the XPS 9520 speaker DSP for the current user (no root).

enable: split card profile (speakers vs. headphones), DSP client as a systemd user service,
EasyEffects autostart parked. disable: removes exactly those files and restores EasyEffects."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

FILES = ('xps9520.so', 'manifest.ttl', 'xps9520.ttl')
MARK = '# xps-audio owned'
HERE = Path(__file__).resolve().parent
DESKTOP = HERE / 'desktop'
SPEAKER_SINK = 'alsa_output.pci-0000_00_1f.3.nova-speaker'
SERVICE = 'nova-xps-dsp.service'
EE_AUTOSTART = 'com.github.wwmm.easyeffects.desktop'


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


def config_root():
    value = os.environ.get('XDG_CONFIG_HOME')
    if value and not os.path.isabs(value):
        raise ValueError('XDG_CONFIG_HOME must be absolute')
    return Path(value) if value else Path.home() / '.config'


def run(*args):
    """Run a helper command; failures are reported, never fatal for disable."""
    # Headless Qt so 'easyeffects -q' works from SSH/systemd without a display.
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=30, env=env)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def dsp_config():
    head = (DESKTOP / 'dsp-client-head.conf').read_text()
    chain = (HERE / 'speaker-filter.conf').read_text()
    chain = '\n'.join(l for l in chain.splitlines() if not l.startswith('# Lab-only'))
    assert chain.count('nova.xps.speaker-only') == 2 and chain.count('context.modules = [') == 1
    # No nofail: if the LV2 cannot load, the client exits and the service shows as failed.
    chain = chain.replace('    flags = [ nofail ]\n', '')
    base = ('context.modules = [\n'
            '  { name = libpipewire-module-rt flags = [ ifexists nofail ] }\n'
            '  { name = libpipewire-module-protocol-native }\n'
            '  { name = libpipewire-module-client-node }\n'
            '  { name = libpipewire-module-adapter }')
    chain = chain.replace('context.modules = [', base, 1)
    return head + chain.replace('nova.xps.speaker-only', SPEAKER_SINK) + '\n'


def managed_files():
    """Target path -> content for every file enable writes."""
    data, conf = data_root() / 'xps-audio', config_root()
    acp = conf / 'alsa-card-profile/mixer'
    return {
        data / 'nova-xps-dsp.conf': dsp_config(),
        data / 'nova-xps-dsp.sh': (DESKTOP / 'nova-xps-dsp.sh').read_text(),
        conf / 'wireplumber/wireplumber.conf.d/90-nova-xps9520.conf': (DESKTOP / '90-nova-xps9520.conf').read_text(),
        acp / 'profile-sets/nova-xps9520.conf': (DESKTOP / 'nova-xps9520.conf').read_text(),
        acp / 'paths/nova-xps-speaker.conf': (DESKTOP / 'paths/nova-xps-speaker.conf').read_text(),
        acp / 'paths/nova-xps-headphones.conf': (DESKTOP / 'paths/nova-xps-headphones.conf').read_text(),
        conf / 'systemd/user' / SERVICE: (DESKTOP / SERVICE).read_text(),
    }


def owned(path):
    try:
        return any(l.startswith(MARK) for l in path.read_text(errors='replace').splitlines()[:3])
    except OSError:
        return False


def enabled_files():
    return [p for p in managed_files() if p.is_file() and owned(p)]


def enable():
    root = data_root() / 'xps-audio'
    bundle = root / 'xps9520-staged.lv2'
    if not (bundle / '.xps-audio-owned').is_file():
        raise ValueError('nothing staged: run install --build first')
    if not (root / 'spa-lv2.so').is_file() or not (root / 'spa-lv2.version').is_file():
        raise ValueError('LV2 host plugin copy missing: run install with --spa-lv2/--spa-version')
    files = managed_files()
    foreign = [str(p) for p in files if p.exists() and not owned(p)]
    if foreign:
        raise ValueError('refusing to overwrite files not owned by xps-audio: ' + ', '.join(foreign))
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name('.' + path.name + '.tmp')
        tmp.write_text(content)
        if path.suffix == '.sh':
            tmp.chmod(0o755)
        tmp.replace(path)
    autostart = config_root() / 'autostart' / EE_AUTOSTART
    if autostart.is_file():
        shutil.move(str(autostart), str(root / ('parked-' + EE_AUTOSTART)))
    run('easyeffects', '-q')
    run('systemctl', '--user', 'daemon-reload')
    run('systemctl', '--user', 'enable', SERVICE)
    run('systemctl', '--user', 'restart', 'wireplumber.service')
    code, out = run('systemctl', '--user', 'restart', SERVICE)
    print('Enabled: speaker DSP active after login; headphones/BT/HDMI/USB direct.')
    if code:
        print('Warning: DSP service did not start (' + out + '); speakers play unprocessed.')
    return 0


def disable():
    root = data_root() / 'xps-audio'
    run('systemctl', '--user', 'disable', '--now', SERVICE)
    removed = 0
    for path in managed_files():
        if path.is_file() and owned(path):
            path.unlink()
            removed += 1
    parked = root / ('parked-' + EE_AUTOSTART)
    autostart = config_root() / 'autostart' / EE_AUTOSTART
    if parked.is_file() and not autostart.exists():
        autostart.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(parked), str(autostart))
    run('systemctl', '--user', 'daemon-reload')
    run('systemctl', '--user', 'restart', 'wireplumber.service')
    if autostart.is_file():
        try:
            subprocess.Popen(['easyeffects', '--hide-window', '--service-mode'], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    print(f'Disabled: {removed} xps-audio file(s) removed; stock audio and EasyEffects restored.')
    return 0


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
        p.add_argument('--spa-lv2', help='libspa-filter-graph-plugin-lv2.so from libspa-0.2-modules-extra')
        p.add_argument('--spa-version', help='package version that plugin belongs to')
    for verb in ('enable', 'disable', 'status', 'uninstall', 'doctor'):
        sub.add_parser(verb)
    args = parser.parse_args(argv)
    try:
        if args.verb == 'enable':
            ok, reason = platform_check()
            if not ok:
                raise ValueError('unsupported platform: ' + reason)
            return enable()
        if args.verb == 'disable':
            return disable()
        root = data_root() / 'xps-audio'
        target = root / 'xps9520-staged.lv2'
        if args.verb in ('install', 'update'):
            ok, reason = platform_check()
            if not ok:
                raise ValueError('unsupported platform: ' + reason)
            print('Staged:', stage(args.build, root))
            if bool(args.spa_lv2) != bool(args.spa_version):
                raise ValueError('--spa-lv2 and --spa-version go together')
            if args.spa_lv2:
                shutil.copyfile(args.spa_lv2, root / 'spa-lv2.so')
                (root / 'spa-lv2.version').write_text(args.spa_version + '\n')
            print('Enabled:', 'yes' if enabled_files() else 'no')
        elif args.verb == 'uninstall':
            if enabled_files():
                raise ValueError('still enabled: run disable first')
            if target.is_symlink() or (target.exists() and not (target / '.xps-audio-owned').is_file()):
                raise ValueError('refusing to remove unowned staging target')
            if target.exists():
                shutil.rmtree(target)
            for name in ('spa-lv2.so', 'spa-lv2.version'):
                (root / name).unlink(missing_ok=True)
            print('Owned staged bundle removed if present; user configuration unchanged.')
        elif args.verb == 'status':
            print('Staged:', target.is_dir() and not target.is_symlink() and (target / '.xps-audio-owned').is_file())
            files = enabled_files()
            print('Enabled:', 'yes' if len(files) == len(managed_files()) else 'partial' if files else 'no')
            code, out = run('systemctl', '--user', 'is-active', SERVICE)
            print('DSP service:', out or 'unknown')
        else:
            ok, reason = platform_check()
            print('Hardware:', reason)
            try:
                result = subprocess.run(['pw-dump'], capture_output=True, text=True, check=True, timeout=10)
                nodes = inspect_graph(result.stdout)
                print('Logical PipeWire nodes:', ', '.join(nodes) or '(none)')
                print('EasyEffects node observed:', any('easyeffects' in n.lower() for n in nodes))
                print('Speaker endpoint present:', SPEAKER_SINK in nodes)
                print('DSP node present:', 'nova.xps.dsp.input' in nodes)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                print('PipeWire inspection unavailable:', exc)
        return 0
    except (OSError, ValueError) as exc:
        print('xps-audio:', exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

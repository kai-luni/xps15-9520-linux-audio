#!/usr/bin/env python3
"""Usage on the XPS: silent-pass.py STAGE_DIR on|off  (STAGE_DIR contains phase4-pilot/).

Bound a silent hardware pass of the private pilot and restore the desktop profile on exit.

Rollback note: the desktop ACP reports every analog route as availability 'unknown'
(no jack detection). After 'off' -> profile, WirePlumber restores the route stored for
the profile, else the highest priority (speaker 10000 > headphones 9900). Route switches
made with save=false (e.g. after a jack change) are not stored, so the restored port can
differ. Saving the same port again is a no-op. Hence desktop streams stay muted, and the
saved port, volume, mute, default sink/source and stream targets are set explicitly before
the streams are unmuted and the result is verified.
"""

import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time
import wave


stage = Path(sys.argv[1])
expected_jack = sys.argv[2] if len(sys.argv) > 2 else 'off'
assert expected_jack in ('on', 'off')
route = 'nova-pilot-headphones' if expected_jack == 'on' else 'nova-pilot-speaker'
card = 'alsa_card.pci-0000_00_1f.3'
sink_name = 'alsa_output.pci-0000_00_1f.3.analog-stereo'
source_name = 'alsa_input.pci-0000_00_1f.3.analog-stereo'
ctl = Path('/proc/asound/PCH')
status = ctl / 'pcm0p/sub0/status'
desktop = dict(os.environ, XDG_RUNTIME_DIR=f'/run/user/{os.getuid()}')
desktop['PULSE_SERVER'] = f'unix:{desktop["XDG_RUNTIME_DIR"]}/pulse/native'
for key in ('PIPEWIRE_REMOTE', 'PIPEWIRE_RUNTIME_DIR', 'PULSE_CLIENTCONFIG'):
    desktop.pop(key, None)


def run(*args, env=desktop):
    p = sp.run(args, env=env, text=True, capture_output=True, timeout=5)
    if p.returncode:
        raise RuntimeError(f'{args}: {p.stderr.strip()} (exit {p.returncode})')
    return p.stdout.strip()


def wait(f, label, duration=5):
    until = time.monotonic() + duration
    while time.monotonic() < until:
        value = f()
        if value:
            return value
        time.sleep(.1)
    raise RuntimeError(f'Timed out: {label}')


def pulse(*args):
    return run('pactl', *args)


def listing(kind):
    return json.loads(pulse('-f', 'json', 'list', kind))


def profile():
    return next(c['active_profile'] for c in listing('cards') if c['name'] == card)


def control(num):
    result = run('amixer', '-c', 'PCH', 'cget', f'numid={num}')
    return re.search(r': values=(.+)', result)[1]


def snapshot():
    def outputs(kind):
        return {x['name']: {k: x[k] for k in ('active_port', 'mute', 'volume', 'index') if k in x}
                for x in listing(kind)}
    def routes(kind, target, refs):
        names = {x['index']: n for n, x in refs.items()}
        return {x['index']: names.get(x[target]) for x in listing(kind)}
    sinks, sources = outputs('sinks'), outputs('sources')
    for nodes in (sinks, sources):
        for item in nodes.values():
            item['volume'] = [v['value'] for v in item['volume'].values()]
    return {'profile': profile(), 'sink': pulse('get-default-sink'), 'source': pulse('get-default-source'),
            'sinks': sinks, 'sources': sources, 'input_links': routes('sink-inputs', 'sink', sinks),
            'output_links': routes('source-outputs', 'source', sources),
            'mixer': {str(i): control(i) for i in (1, 2, 3, 4, 5, 6, 13, 14, 17)}}


def core_dump(env):
    return json.loads(run('pw-dump', env=env))


def prop(obj):
    return obj.get('info', {}).get('props', {})


def silent_wav():
    path = stage / 'silent.wav'
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(bytes(48000 * 4 * 3))
    return path


def stop(p):
    if p and p.poll() is None:
        os.killpg(p.pid, signal.SIGTERM)
        try:
            p.wait(timeout=4)
        except sp.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(timeout=2)


def stop_private(p):
    if p and p.poll() is None:
        children = Path(f'/proc/{p.pid}/task/{p.pid}/children')
        for pid in children.read_text().split():
            cmd = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
            if str(stage/'phase4-pilot/run-private.sh').encode() in cmd:
                os.kill(int(pid), signal.SIGTERM)
                try:
                    p.wait(timeout=5)
                    return
                except sp.TimeoutExpired:
                    break
    stop(p)


def safety_handler(sig, _):
    raise InterruptedError(f'Signal {sig}')


for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, safety_handler)

before = snapshot()
(stage / 'before.json').write_text(json.dumps(before, indent=2))
assert before['profile'] == 'output:analog-stereo+input:analog-stereo', before['profile']
assert before['mixer']['17'] == expected_jack, 'Unexpected jack condition.'
assert not before['output_links'], 'A capture stream is active, aborting without changes.'
assert all((ctl / f'pcm{i}p/sub0/status').read_text().strip() == 'closed' for i in (3, 7, 8, 9))
store = stage / 'pch.state'
run('alsactl', '-L', '-f', store, 'store', 'PCH')
assert store.stat().st_size
print(f'Before: {before["profile"]}; sink={before["sink"]}; jack={expected_jack}; setup ready', flush=True)

attempted = False
private = player = None
private_socket = None
muted = {}
try:
    attempted = True
    for item in listing('sink-inputs'):
        if not item['mute']:
            pulse('set-sink-input-mute', str(item['index']), '1')
            muted[item['index']] = True
    pulse('set-card-profile', card, 'off')
    wait(lambda: profile() == 'off' and status.read_text().strip() == 'closed', 'desktop releases PCM')
    log = stage / 'launch.log'
    with log.open('wb') as output:
        private = sp.Popen(['dbus-run-session', '--', 'bash', str(stage/'phase4-pilot/run-private.sh'), '--hardware'],
                           env=desktop, stdout=output, stderr=sp.STDOUT, start_new_session=True)
    def discover():
        match = re.search(r'^Privater Socket: (.+)$', log.read_text(), re.M)
        if private.poll() is not None:
            raise RuntimeError(log.read_text())
        return Path(match[1]) if match and Path(match[1]).is_socket() else None
    private_socket = wait(discover, 'private audio graph')
    print(f'Private graph: {private_socket}', flush=True)
    private_env = dict(desktop, PIPEWIRE_RUNTIME_DIR=str(private_socket.parent), PIPEWIRE_REMOTE='pipewire-0')
    def device_and_nodes():
        dump = core_dump(private_env)
        devices = [x for x in dump if x['type'] == 'PipeWire:Interface:Device' and prop(x).get('device.api') == 'alsa']
        sinks = [x for x in dump if prop(x).get('media.class') == 'Audio/Sink']
        if len(devices) != 1 or len(sinks) != 1:
            return None
        if not prop(sinks[0]).get('node.name', '').endswith('.'+route):
            return None
        if not devices[0]['info']['params'].get('Route'):
            return None  # route params can trail the sink node by a moment
        (stage/'private.json').write_text(json.dumps(dump, indent=2))
        return devices[0], sinks[0]
    try:
        device, sink = wait(device_and_nodes, f'exclusive {route} node')
    except RuntimeError:
        (stage/'private.json').write_text(json.dumps(core_dump(private_env), indent=2))
        raise
    params = device['info']['params']
    print('Private device route:', [(p.get('name'), p.get('available')) for p in params.get('Route', [])], flush=True)
    assert prop(device).get('device.name') == card
    assert any(p.get('name') == route for p in params['Route']), params.get('Route')
    assert any(p.get('name') == 'output:'+route for p in params['Profile']), params.get('Profile')
    availability = {x.get('name'): x.get('available') for x in params['EnumRoute']}
    print('Private availability:', availability, flush=True)
    assert availability == {'nova-pilot-headphones': 'yes' if expected_jack == 'on' else 'no',
                            'nova-pilot-speaker': 'no' if expected_jack == 'on' else 'yes'}, availability
    expected_hp = 'on,on' if expected_jack == 'on' else 'off,off'
    expected_sp = 'off,off' if expected_jack == 'on' else 'on,on'
    def check_path():
        observed = {i: control(i) for i in (2, 4, 5, 17)}
        print('Mixer:', observed, flush=True)
        assert profile() == 'off' and observed == {2: expected_hp, 4: expected_sp, 5: expected_sp, 17: expected_jack}, observed
    check_path()
    with (stage/'player.log').open('wb') as output:
        player = sp.Popen(['pw-play', '--target', prop(sink)['node.name'], silent_wav()], env=private_env,
                          stdout=output, stderr=sp.STDOUT, start_new_session=True)
    wait(lambda: status.read_text().startswith('state: RUNNING'), 'private-only silent PCM playback')
    params = (status.parent/'hw_params').read_text()
    print(params, end='', flush=True)
    assert 'channels: 2' in params and 'rate: 48000' in params
    check_path()
    assert player.wait(timeout=6) == 0
    print(f'SILENT FIXTURE PASS on {route}; inactive output mixer off, no acoustic claim.', flush=True)
finally:
    try:
        stop(player)
    except Exception as exc:
        print(f'Player teardown warning: {exc}', flush=True)
    try:
        stop_private(private)
    except Exception as exc:
        print(f'Private teardown warning: {exc}', flush=True)
        stop(private)
    if private_socket and private_socket.is_socket():
        print(f'Warning: stale private socket after process teardown: {private_socket}', flush=True)
    if attempted:
        try:
            if profile() == 'off':
                run('alsactl', '-L', '-I', '-P', '-f', store, 'restore', 'PCH')
        finally:
            pulse('set-card-profile', card, before['profile'])
        try:
            wait(lambda: any(x['name'] == sink_name for x in listing('sinks')), 'desktop analog sink back')
            time.sleep(1)  # let WirePlumber finish its own route selection first
            auto = snapshot()
            (stage/'after-auto.json').write_text(json.dumps(auto, indent=2))
            want = before['sinks'][sink_name]
            got = auto['sinks'][sink_name]
            print(f'WirePlumber restored port {got["active_port"]} (saved: {want["active_port"]})', flush=True)
            if got['active_port'] != want['active_port']:
                pulse('set-sink-mute', sink_name, '1')
                pulse('set-sink-port', sink_name, want['active_port'])
            pulse('set-sink-volume', sink_name, *map(str, want['volume']))
            pulse('set-sink-mute', sink_name, '1' if want['mute'] else '0')
            src = before['sources'][source_name]
            if auto['sources'][source_name]['active_port'] != src['active_port']:
                pulse('set-source-port', source_name, src['active_port'])
            pulse('set-default-sink', before['sink'])
            pulse('set-default-source', before['source'])
            for index, target in before['input_links'].items():
                if target:
                    try:
                        pulse('move-sink-input', str(index), target)
                    except RuntimeError as exc:
                        print(f'Stream {index} not moved (gone?): {exc}', flush=True)
            time.sleep(.5)
        finally:
            for index in muted:
                try:
                    pulse('set-sink-input-mute', str(index), '0')
                except RuntimeError as exc:
                    print(f'Stream unmute warning: {exc}', flush=True)
        after = snapshot()
        (stage/'after.json').write_text(json.dumps(after, indent=2))
        for key in ('profile', 'sink', 'source', 'mixer'):
            assert before[key] == after[key], (key, before[key], after[key])
        for key in ('sinks', 'sources'):
            for name in before[key]:
                x = {k: v for k, v in before[key][name].items() if k != 'index'}
                y = {k: v for k, v in after[key][name].items() if k != 'index'}
                assert x == y, (name, x, y)
        for key in ('input_links', 'output_links'):
            assert all(before[key][i] == after[key][i] for i in before[key].keys() & after[key].keys()), key
        print('ROLLBACK VERIFIED: desktop profile, defaults, active ports, volume, mute, mixer and surviving stream targets.', flush=True)

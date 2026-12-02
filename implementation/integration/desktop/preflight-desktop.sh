#!/usr/bin/env bash
# Hardware-free preflight of the permanent setup on the XPS (developer tool, not installed).
# Private PipeWire + WirePlumber without hardware monitors, null sinks standing in for the
# split speaker/headphone endpoints, then the real launcher nova-xps-dsp.sh from a staged
# XDG_DATA_HOME. Checks: version guard, plugin load, smart-filter routing of a default
# stream through the DSP, direct headphone stream, non-silent DSP output, no ALSA node.
# Usage: preflight-desktop.sh DATA_HOME   (DATA_HOME/xps-audio/ as written by xps-audio.py)
set -euo pipefail
DATA=$(realpath "$1")
P=$(mktemp -d "${XDG_RUNTIME_DIR:?}/xps-desk-pre.XXXXXX")
core= wp= dsp= play= rec=
cleanup() {
  rc=$?
  if (( rc )) && [[ -f $P/dsp.log ]]; then echo "--- dsp.log"; tail -20 "$P/dsp.log"; fi
  for pid in $rec $play $dsp $wp $core; do kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
  rm -rf "$P"
}
trap cleanup EXIT
unset PIPEWIRE_CONFIG_DIR PIPEWIRE_CONFIG_NAME PIPEWIRE_CORE
export XDG_RUNTIME_DIR=$P PIPEWIRE_RUNTIME_DIR=$P PIPEWIRE_REMOTE=pipewire-0 XDG_CONFIG_HOME=$P/conf \
       XDG_STATE_HOME=$P/state XDG_DATA_HOME=$DATA
mkdir -p "$P/conf/wireplumber/wireplumber.conf.d"
printf 'wireplumber.profiles = { main = {\n hardware.audio = disabled\n hardware.bluetooth = disabled\n hardware.video-capture = disabled\n} }\n' \
  >"$P/conf/wireplumber/wireplumber.conf.d/95-no-hardware.conf"

# 1. Version guard: a mismatching package version must refuse with exit 3.
cp -a "$DATA/xps-audio" "$P/guard"
echo "0.0-not-installed" >"$P/guard/spa-lv2.version"
mkdir -p "$P/gdata" && mv "$P/guard" "$P/gdata/xps-audio"
set +e; XDG_DATA_HOME=$P/gdata bash "$DATA/xps-audio/nova-xps-dsp.sh" 2>"$P/guard.log"; rc=$?; set -e
echo "version guard: exit $rc ($(<"$P/guard.log"))"
[[ $rc == 3 ]]

# 2. Private graph with stand-in endpoints.
pipewire >"$P/core.log" 2>&1 & core=$!
for ((i=0;i<50;i++)); do [[ -S $P/pipewire-0 ]] && break; sleep .1; done
[[ -S $P/pipewire-0 ]] || { cat "$P/core.log"; exit 1; }
wireplumber >"$P/wp.log" 2>&1 & wp=$!
sleep 1
for n in alsa_output.pci-0000_00_1f.3.nova-speaker:1500 alsa_output.pci-0000_00_1f.3.nova-headphones:900; do
  pw-cli create-node adapter "{ factory.name = support.null-audio-sink node.name = \"${n%:*}\" media.class = Audio/Sink object.linger = true audio.position = [ FL FR ] audio.rate = 48000 node.driver = true priority.session = ${n#*:} priority.driver = ${n#*:} }" >/dev/null
done
bash "$DATA/xps-audio/nova-xps-dsp.sh" >"$P/dsp.log" 2>&1 & dsp=$!
sleep 2
kill -0 "$dsp" || { echo "DSP client exited"; cat "$P/dsp.log"; exit 1; }

# 3. Default stream (no target) must pass through the DSP; a headphone stream must not.
python3 - "$P/tone.wav" <<'EOF'
import math, struct, sys, wave
w = wave.open(sys.argv[1], 'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
w.writeframes(b''.join(struct.pack('<hh', *(2 * [int(3000 * math.sin(2 * math.pi * 220 * i / 48000))])) for i in range(48000 * 30)))
EOF
pw-play "$P/tone.wav" & play=$!
pw-record --target alsa_output.pci-0000_00_1f.3.nova-speaker -P '{ stream.capture.sink = true }' \
  --rate 48000 --channels 2 --format s16 "$P/out.wav" >"$P/rec.log" 2>&1 & rec=$!
sleep 6
pw-dump >"$P/dump.json"
pw-link -l >"$P/links.txt"
timeout 3 pw-play --target alsa_output.pci-0000_00_1f.3.nova-headphones -P '{ node.name = nova-hp-test }' "$P/tone.wav" & hp=$!
sleep 1.5
pw-link -l >"$P/links-hp.txt"
kill $hp 2>/dev/null || true; wait $hp 2>/dev/null || true
kill $rec; wait $rec || true
python3 - "$P" <<'EOF'
import array, json, re, sys, wave
P = sys.argv[1]
d = json.load(open(P + '/dump.json'))
nodes = {o['id']: o['info']['props'] for o in d if o['type'].endswith('Node')}
names = sorted(p.get('node.name', '') for p in nodes.values())
print('nodes:', [n for n in names if n])
assert {'nova.xps.dsp.input', 'nova.xps.dsp.output'} <= set(names), 'DSP nodes missing'
assert not any('api.alsa' in json.dumps(p) for p in nodes.values()), 'ALSA node in preflight graph'
links = open(P + '/links.txt').read()
def peers(text, src):
    out, cur = set(), None
    for line in text.splitlines():
        if not line.startswith(' '):
            cur = line.split(':')[0]
        elif '|->' in line and cur == src:
            out.add(line.split('|->')[1].strip().split(':')[0])
    return out
play = [p.get('node.name') for p in nodes.values() if p.get('application.process.binary') == 'pw-play']
src = play[0] if play else 'pw-play'
print('default stream ->', peers(links, src), '| dsp.output ->', peers(links, 'nova.xps.dsp.output'))
assert peers(links, src) == {'nova.xps.dsp.input'}, 'default stream bypasses the DSP'
assert peers(links, 'nova.xps.dsp.output') == {'alsa_output.pci-0000_00_1f.3.nova-speaker'}
hp = open(P + '/links-hp.txt').read()
hp_targets = peers(hp, 'nova-hp-test')
print('headphone stream ->', hp_targets)
assert hp_targets == {'alsa_output.pci-0000_00_1f.3.nova-headphones'}, 'headphone stream not direct'
w = wave.open(P + '/out.wav'); x = array.array('h', w.readframes(w.getnframes()))
blocks = [max(abs(v) for v in x[i:i + 960]) / 32768 for i in range(96000, len(x) - 960, 960)]
print(f'speaker output: {len(x) // 2 / 48000:.1f}s, peak {max(blocks):.3f}, silent 10 ms blocks after 1 s: {sum(b == 0 for b in blocks)} of {len(blocks)}')
assert max(blocks) > 0.01
EOF
timeout 5 pw-top -b -n 2 | grep -E 'nova|null' | tail -4 || true
echo "dsp.log: $(grep -ciE 'error|fail' "$P/dsp.log" || true) error lines"
echo PREFLIGHT OK

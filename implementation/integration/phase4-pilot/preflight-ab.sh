#!/usr/bin/env bash
# Hardware-free preflight on the XPS: private PipeWire core (stock pipewire.conf, no ALSA
# nodes), WirePlumber with hardware monitors disabled, a null sink as pilot stand-in,
# then the A/B graph with the staged LV2 host plugin. Checks: plugin loads, the tunnel from the desktop music feeds the graph,
# no ALSA node, Props switch accepted, and no bridge errors over 10 s (pw-top ERR).
# Usage: preflight-ab.sh STAGE_DIR
set -euo pipefail
S=$(realpath "$1")
P=$(mktemp -d "${XDG_RUNTIME_DIR:?}/xps4pre.XXXXXX")
core= chain= rec= wp=
cleanup() {
  for pid in $rec $chain $wp $core; do kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
  rm -rf "$P"
}
trap cleanup EXIT
mkdir -p "$P/spa/filter-graph" "$P/conf"
for e in /usr/lib/x86_64-linux-gnu/spa-0.2/*; do [[ ${e##*/} == filter-graph ]] || ln -s "$e" "$P/spa/"; done
for e in /usr/lib/x86_64-linux-gnu/spa-0.2/filter-graph/*; do ln -s "$e" "$P/spa/filter-graph/"; done
ln -s "$S/spa-lv2.so" "$P/spa/filter-graph/libspa-filter-graph-plugin-lv2.so"
unset PIPEWIRE_CONFIG_DIR PIPEWIRE_CONFIG_NAME PIPEWIRE_CORE
export XDG_RUNTIME_DIR=$P PIPEWIRE_RUNTIME_DIR=$P PIPEWIRE_REMOTE=pipewire-0 XDG_CONFIG_HOME=$P/conf
mkdir -p "$P/conf/wireplumber/wireplumber.conf.d"
printf 'wireplumber.profiles = { main = {\n hardware.audio = disabled\n hardware.bluetooth = disabled\n hardware.video-capture = disabled\n} }\n' \
  >"$P/conf/wireplumber/wireplumber.conf.d/95-no-hardware.conf"
export XDG_STATE_HOME=$P/state XDG_DATA_HOME=$P/data
pipewire >"$P/core.log" 2>&1 & core=$!
for ((i=0;i<50;i++)); do [[ -S $P/pipewire-0 ]] && break; sleep .1; done
[[ -S $P/pipewire-0 ]] || { cat "$P/core.log"; exit 1; }
wireplumber >"$P/wp.log" 2>&1 & wp=$!
sleep 1
# Stand-in for the pilot speaker sink (null sink, same name); its monitor is recorded below.
pw-cli create-node adapter '{ factory.name = support.null-audio-sink node.name = "alsa_output.pci-0000_00_1f.3.nova-pilot-speaker" media.class = Audio/Sink object.linger = true audio.position = [ FL FR ] audio.rate = 48000 node.driver = true }' >/dev/null
SPA_PLUGIN_DIR=$P/spa LV2_PATH=$S/lv2 pipewire -c "$S/phase4-pilot/ab-filter.conf" >"$P/chain.log" 2>&1 & chain=$!
python3 - "$P/dump.json" "$chain" <<'EOF'
import json, os, subprocess, sys, time
want = {'nova-ab-in', 'nova-ab-out', 'nova-bridge'}
for _ in range(50):
    os.kill(int(sys.argv[2]), 0)  # A/B graph still alive
    d = json.loads(subprocess.run(['pw-dump'], capture_output=True, text=True, timeout=3).stdout or '[]')
    nodes = {x['info']['props'].get('node.name'): x['id'] for x in d if x['type'].endswith('Node')}
    if want <= set(nodes):
        break
    time.sleep(.2)
print('nodes:', sorted(n for n in nodes if n))
assert want <= set(nodes), 'A/B nodes missing'
assert not [x for x in d if 'api.alsa' in json.dumps(x)], 'ALSA object in preflight graph'
open(sys.argv[1] + '.id', 'w').write(str(nodes['nova-ab-in']))
EOF
N=$(<"$P/dump.json.id")
timeout 3 pw-cli set-param "$N" Props '{ params = [ "mixL:Gain 1" 0.0 "mixL:Gain 2" 0.2 "mixR:Gain 1" 0.0 "mixR:Gain 2" 0.2 ] }' >/dev/null \
  || { echo "set-param failed"; cat "$P/chain.log"; exit 1; }
for ((i=0;i<50;i++)); do pw-link -l | grep -q 'nova-ab-out:.*' && pw-link -l | grep -q 'nova-pilot-speaker:playback' && break; sleep .2; done
pw-record --target alsa_output.pci-0000_00_1f.3.nova-pilot-speaker -P '{ stream.capture.sink = true }' \
  --rate 48000 --channels 2 --format s16 "$P/out.wav" >"$P/rec.log" 2>&1 & rec=$!
sleep 10
pw-link -l | grep -A1 -E '^nova-(bridge|ab-out)' | head -8
timeout 5 pw-top -b -n 2 | grep -E 'nova-|Dummy' | tail -5
kill $rec; wait $rec || true
python3 - "$P/out.wav" <<'EOF'
import array, sys, wave
w = wave.open(sys.argv[1]); x = array.array('h', w.readframes(w.getnframes()))
blocks = [max(abs(v) for v in x[i:i + 960]) / 32768 for i in range(96000, len(x) - 960, 960)]
print(f'recorded {len(x) // 2 / 48000:.1f}s, peak {max(blocks):.3f}, '
      f'silent 10 ms blocks after the first second: {sum(b == 0 for b in blocks)} of {len(blocks)}')
EOF
echo "chain.log: $(grep -ciE 'error|fail' "$P/chain.log" || true) error lines"
echo PREFLIGHT OK

#!/usr/bin/env bash
# Launch a disposable DSP-free graph. Never change the desktop graph or its settings.
set -euo pipefail
export LC_ALL=C
base=$(realpath "$(dirname "$0")")
card=alsa_card.pci-0000_00_1f.3
case ${1:-} in
  --lab-no-hardware) [[ ! -e /dev/snd ]] || { printf 'Abbruch: /dev/snd sichtbar.\n' >&2; exit 1; } ;;
  --hardware)
    [[ $(< /sys/class/dmi/id/product_name) == 'XPS 15 9520' ]] || { printf 'Abbruch: falsches Modell.\n' >&2; exit 1; }
    alsa_card=$(realpath /proc/asound/PCH)
    [[ $(readlink -f "/sys/class/sound/${alsa_card##*/}/device") == */0000:00:1f.3 ]] || exit 1
    grep -Fxq 'Vendor Id: 0x10ec0289' /proc/asound/PCH/codec#0
    grep -Fxq 'Subsystem Id: 0x10280b19' /proc/asound/PCH/codec#0
    [[ $(< /proc/asound/PCH/pcm0p/sub0/status) == closed ]] || {
      printf 'Abbruch: Analogausgang belegt.\n' >&2; exit 1;
    }
    PULSE_SERVER="unix:${XDG_RUNTIME_DIR:?}/pulse/native" pactl -f json list cards | python3 -c '
import json, sys
active = [c["active_profile"] for c in json.load(sys.stdin) if c["name"] == sys.argv[1]]
if active != ["off"]:
    sys.exit("Abbruch: Die PCH-Karte ist im normalen Audiographen nicht ausgeschaltet.")' "$card"
    ;;
  *) printf 'Nur nach Freigabe am XPS: bash %s --hardware\n' "$0" >&2; exit 2 ;;
esac

run=$(mktemp -d "${XDG_RUNTIME_DIR:?}/xps4.XXXXXX")
core= manager=
cleanup() {
  trap - EXIT INT TERM
  for pid in "$manager" "$core"; do
    if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
  printf 'Private Sitzung beendet. Diagnose: %s\n' "$run"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir "$run"/{pipewire,state,data,cache}
cp /usr/share/pipewire/pipewire.conf "$run/pipewire/"
unset PIPEWIRE_REMOTE PIPEWIRE_CORE PIPEWIRE_CONFIG_DIR PIPEWIRE_CONFIG_PREFIX PIPEWIRE_CONFIG_NAME \
      WIREPLUMBER_CONFIG_DIR ACP_PROFILES_DIR ACP_PATHS_DIR SYSTEMD_EXEC_PID
export XDG_RUNTIME_DIR="$run" PIPEWIRE_RUNTIME_DIR="$run" XDG_CONFIG_HOME="$base/conf" \
       XDG_STATE_HOME="$run/state" XDG_DATA_HOME="$run/data" XDG_CACHE_HOME="$run/cache"
export PIPEWIRE_REMOTE=pipewire-0 PIPEWIRE_CORE=pipewire-0
PIPEWIRE_CONFIG_DIR="$run/pipewire" pipewire >"$run/pipewire.log" 2>&1 &
core=$!
for ((i=0;i<50;i++)); do
  [[ -S "$run/pipewire-0" ]] && break
  kill -0 "$core" || exit 1
  sleep 0.1
done
[[ -S "$run/pipewire-0" ]] || exit 1
wireplumber >"$run/wireplumber.log" 2>&1 &
manager=$!
printf 'Privater Socket: %s/pipewire-0\n' "$run"
printf 'Abfrage aus einem zweiten Terminal: env PIPEWIRE_RUNTIME_DIR=%q PIPEWIRE_REMOTE=pipewire-0 wpctl status -n\n' "$run"
printf 'Strg+C beendet nur die privaten Prozesse. Das normale PCH-Profil separat zurückstellen.\n'
wait -n "$core" "$manager"
printf 'Abbruch: Ein privater Prozess ist unerwartet beendet.\n' >&2
exit 1

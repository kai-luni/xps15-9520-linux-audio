#!/usr/bin/env bash
# xps-audio owned: start the speaker DSP client. Refuses (speakers then play unprocessed)
# when the PipeWire packages differ from the version the copied LV2 host plugin came from.
set -euo pipefail
root=${XDG_DATA_HOME:-$HOME/.local/share}/xps-audio
want=$(<"$root/spa-lv2.version")
have=$(dpkg-query -W -f='${Version}' libspa-0.2-modules 2>/dev/null || true)
system=/usr/lib/x86_64-linux-gnu/spa-0.2
if [[ -e $system/filter-graph/libspa-filter-graph-plugin-lv2.so ]]; then
  spa=$system    # distribution LV2 host installed: use it, no overlay needed
elif [[ $have == "$want" ]]; then
  spa=${XDG_RUNTIME_DIR:?}/nova-xps-dsp-spa
  rm -rf "$spa"; mkdir -p "$spa/filter-graph"
  for e in "$system"/*; do [[ ${e##*/} == filter-graph ]] || ln -s "$e" "$spa/"; done
  for e in "$system"/filter-graph/*; do ln -s "$e" "$spa/filter-graph/"; done
  ln -s "$root/spa-lv2.so" "$spa/filter-graph/libspa-filter-graph-plugin-lv2.so"
else
  echo "nova-xps-dsp: libspa-0.2-modules is '$have', LV2 host copy is for '$want'; DSP not started." >&2
  exit 3
fi
export SPA_PLUGIN_DIR=$spa LV2_PATH=$root
exec pipewire -c "$root/nova-xps-dsp.conf"

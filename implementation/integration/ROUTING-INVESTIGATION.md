# XPS 9520 routing investigation (not an installer)

**Status: the private graph is tested; activation on the XPS remains blocked.** The lifecycle CLI can stage a build and remove it again, but never activates any configuration. Do not deploy a static smart filter against a node that can also carry headphones.

## Evidence

The locally installed `wireplumber --version` reports 0.5.13, and `pipewire --version` reports 1.6.2. In the installed 0.5.13 source file `/usr/share/wireplumber/scripts/lib/filter-utils.lua`, `getFilterSmartTarget` parses `filter.smart.target`, iterates `SiLinkable` targets, obtains each associated node, and compares each rule against `n_target.properties[key]`. It does not inspect the device's active `Route` parameter. Thus a node name alone cannot distinguish speaker from headphone when the same node is reused. WirePlumber's smart-filter documentation also specifies matching target-node properties: https://pipewire.pages.freedesktop.org/wireplumber/policies/smart_filters.html . The online page is newer than 0.5.13; the installed 0.5.13 implementation is the version-specific evidence.

A separate hardware path has not been established or verified. Assigning a target by guessed node name or following the current default would violate the headphone/external fail-closed requirement. A polling daemon which merely observes route changes cannot guarantee fail-closed behavior across the transition, daemon failure, or graph reconnection: links can carry audio before the observer responds. A safe design needs an authoritative, synchronous policy gate, or a separately documented speaker-only hardware endpoint, and must be validated under switch and failure races.

## Verified in the private graph [E]

- `speaker-filter.conf` loads the real LV2, with a smart target **and** an explicit `target.object` on its playback stream. With only the smart target, the first test observed a fallback link before the pair was recognised. With both, the tested playback stream links only to the named speaker sink, using `node.dont-fallback = true`.
- `tests/test_routing.py`: a running default stream switches from synthetic speaker DSP to direct headphones and back; separately targeted headphones, Bluetooth, HDMI and USB are direct. Removing the speaker and restarting WirePlumber leaves the DSP output disconnected; recreating the speaker lets it reconnect. With the LV2 missing, the filter does not load and ordinary speaker/headphone playback is direct. This tests logical links, not physical jack detection or continuous absence of transient samples on hardware.
- `tests/test_pipewire.py`: test signal through the actual LV2, 72,000 aligned stereo frames, with no numerical difference at the reported relative-RMS precision against the standalone renderer. `tests/test_lifecycle.py`: non-XPS and unowned targets rejected, idempotent staging/removal, old staging preserved on incomplete update, activation refused.

## Next: isolate the physical speaker route

On the XPS, `live/linux00/alsa-pw.txt` shows a single analog sink, with `analog-output-speaker` and `analog-output-headphones` as ports. PipeWire 1.6.2 ACP applies one mixer path per ALSA device (`acp_device_set_port` / `pa_alsa_path_select`). Two labels within the same profile do not create two hardware endpoints.

Prefer separate logical endpoints backed by mutually exclusive per-route profiles (ACP or UCM, same stereo PCM), **if** jack availability, mute ordering and automatic switching can be demonstrated. This does not require separate speaker DACs. A route-aware frontend that merely observes ALSA or PipeWire notifications can leave an existing audio link active across the physical mixer switch. Do not use it as the sole gate. A synchronous gate is only viable if every route-changing path is covered, including direct route requests and HDA jack automute. Retain the normal Linux configuration as the fallback.

Before enabling: on the XPS verify model/codec, a real speaker-only target with the jack inserted/removed, output and mute before/during/after switches, unplug/replug with active streams, login/restart/resume, hardware/software gain and KDE volume control, EasyEffects bypass, and rollback. Current `volume = 0.44` in the lab graph is a fixed tuning parameter, not wired to KDE. A live test or deployment requires Kai's approval.

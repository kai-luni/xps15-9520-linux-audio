# Dell XPS 15 9520: Windows-Lautsprecherklang unter Linux

Nativer Stereo-DSP (C11, LV2) für die eingebauten Lautsprecher des Dell XPS 15 9520 (Realtek ALC289, `SUBSYS_10280B19`) unter PipeWire/WirePlumber. Er bildet die Windows-Klangverarbeitung (MaxxAudio/SST-EQs, lautstärkeabhängige Kurven, Kompressor, Bass/Höhen) aus den unter Windows ausgelesenen Parametern nach, mit Lautsprecherschutz am Ende der Kette.

- Nur die Lautsprecher laufen durch den DSP; Kopfhörer, Bluetooth, HDMI und USB bleiben unverändert.
- Einrichtung pro Benutzer, ohne Root, abschaltbar mit einem Befehl.
- `windows-dsp-parameters.json`: ausgelesene Windows-Parameter, Grundlage des Builds.

Bauen, Testen und Einrichten: [`implementation/README.md`](implementation/README.md).

Lizenz: MIT (siehe `LICENSE`); der mitgelieferte LV2-Header behält seine eigene Lizenz (`implementation/engine/vendor/LV2-COPYING`). Keine Gewähr; nur für dieses Modell geprüft (Kubuntu 26.04, PipeWire 1.6.2).

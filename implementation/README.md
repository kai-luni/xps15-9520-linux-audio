# XPS 15 9520: nativer Stereo-DSP

**Status: offline und in einem isolierten PipeWire/WirePlumber-Graphen getestet; nicht auf dem XPS installiert oder aktiviert.** Die Datei `integration/speaker-filter.conf` ist eine Laborkonfiguration, kein Login-Drop-in. Sie darf insbesondere nicht auf `analog-stereo` umgebogen werden. Dieser Ausgang kann auf dem XPS auch den Klinkenkopfhörer speisen.

## Bauen und prüfen

Die folgenden Befehle im Verzeichnis `implementation/` ausführen. `make all` braucht C11-Compiler, Make und Python 3; für die DSP-Messungen und den Referenzvergleich zusätzlich NumPy/SciPy. `make check` nutzt `pipewire`, `wireplumber`, `pw-*`, `wpctl`, LV2-Filter-Chain-Unterstützung und `dbus-run-session`. Der vollständige Lauf wurde im hardwarefreien Bubblewrap-Sandbox ohne Zugriff auf `/dev/snd` durchgeführt. Kein Verzeichnis in der Audio-Konfiguration wird dabei beschrieben.

```sh
export BUILD="$(mktemp -d "${TMPDIR:-$HOME/.cache}/xps9520-native.XXXXXX")"
make all
make check
make compare
```

Zwei Builds mit demselben lokalen Toolchain lieferten fünf bytegleiche Artefakte (generierter Header, Renderer, LV2-Bibliothek und zwei TTL-Dateien). Für `make compare` müssen die Windows-Aufnahmen im bestehenden Projektbaum liegen. Die Laufzeitangabe misst den Offline-Renderer einschließlich IPC auf dem Entwicklungsrechner, nicht die tatsächliche Latenz oder CPU-Last auf dem XPS.

## DSP und Herkunft

`engine/profile.py` überprüft `../windows-dsp-parameters.json` und erzeugt daraus `profile.h`. `engine/dsp.c` implementiert Stereo-Verarbeitung ohne Allokation pro Audioblock; `engine/lv2.c` ist der PipeWire-kompatible LV2-Adapter. Die Standard-Filter-Chain liefert Graph und Audio-Puffer, das Plugin koppelt die lautstärkeabhängigen Stufen und den stets aktiven Ausgangsschutz. PEQs, Lautstärkekurven und Residualbänder lassen sich so im identischen Code testen wie im Audio-Graphen; kein EasyEffects, Windows-Dienst oder Windows-Binary ist für die Ausführung nötig.

| Bit in `stages` | Stufe | Evidenz und Grenze |
|---:|---|---|
| 1 | MFX-EQ | Exportierte SST-Biquads bei 48 kHz; Q30, signiertes int32, `[b1,b2,−a1,−a2,b0]`. Reihenfolge, Koeffizientenskalierung und Polstabilität geprüft; Impulsantwort gegen unabhängige Referenz getestet. |
| 2 | EFX-EQ | Wie MFX; bei anderen Raten werden die Filter umgesetzt, nicht als Originalmessung ausgegeben. |
| 4 | Lautstärkekurven / PEQ3 | Acht exportierte Kurven, interpoliert. Rekonstruierter Anker 420,75 ‰, bezogen auf die gespeicherten Zielwerte; Windows-`volume_scalar` des Loopbacks war 0,28. Diese Größen sind nicht identisch. PEQ3 und die Zuordnung/Skalierung der Kurven sind nicht für den gesamten KDE-Lautstärkebereich kalibriert. |
| 8 | Kompressor / Leveler | Extrahierte Parameter als Ausgangspunkt; Kennlinie, Zeitverhalten und begrenzte Anhebung sind Annäherungen. Unbekannte 9 dB IVolume-Makeup nicht übernommen. |
| 16 | Multiband | Drei digitale Residualbänder mit Kompression; keine Behauptung, Waves- oder TI-Weichen nachzubilden. |
| 32 | MaxxBass-Annäherung | Begrenzte gerade/ungerade Oberwellen aus bandbegrenztem Bass. Kein Kopieren von Verstärkerparametern. |
| 64 | MaxxHF / Klangabgleich | Höhenbearbeitung plus aus dem Loopback abgeleitete Korrekturfilter; kein Nachweis des Originalalgorithmus. |
| 128 | Maxx3D / Center | Mid/Side-Anpassung mit exportiertem Center-Verhältnis; räumliche Originalfunktion nicht rekonstruiert. |

`stages=255` schaltet die acht Stufen ein, `0` schaltet sie aus, nicht aber den Schutz. `gate=0` schließt den Ausgang, ist aber keine Hardware-/Routing-Freigabe. Der digitale Sample-Peak bleibt bei höchstens −3 dBFS, der DSP verwendet bei aktiven Stufen zusätzlich Headroom. Das ist **kein** Nachweis für True Peak, thermischen Schutz oder sichere Membranauslenkung. TI-Filter bei 400 Hz/3 kHz und Verstärker- oder Schutzparameter bleiben unberührt.

## Verifizierter Referenzvergleich

Digitale, zeitlich ausgerichtete 48-kHz-WASAPI-Loopbacks: `20261202-101704_enh_on` und `20261202-103757_enh_off_verified`, mit identischem Stimulus; `20261202-102126_enh_off` ist als AUS-Referenz ungültig. Die Messung belegt EQ, Pegelabhängigkeit und Nichtlinearität an diesem digitalen Abgriff; sie misst weder Lautsprecher im Raum noch Verstärkerschutz oder unterschiedliche Windows-Lautstärkeeinstellungen.

- RMS der Pegeldifferenzen an acht Frequenzpunkten gegenüber Windows AN (auf 1 kHz bezogen): −20-dB-Sweep **1,53 dB**, −40-dB-Sweep **4,35 dB**, L/R-Sweeps **2,67/2,48 dB**. Leise und einseitige Signale sind deutlich weniger originalgetreu.
- 60-Hz-Ton: H2/H3 nativ **−43,48/−31,53 dBc**, Windows AN **−40,51/−30,79 dBc**. Übersprechen bei 1 kHz: etwa **−18,69 dB** nativ gegenüber **−12 dB** unter Windows. Stufen und Bursts zeigen weitere Abweichungen der Dynamik; siehe `make compare`.
- 3,6 Mio. Stereo-Frames ergaben maximal **−18,67 dBFS** beim Referenzstimulus; synthetische Stresssignale sind gesondert geprüft. Der PipeWire-Render stimmte auf 72.000 ausgerichteten Frames bis zur ausgegebenen relativen RMS-Präzision (`0.000000`) mit dem Offline-Render überein.

## Bedienung und offene Abnahme

`python3 integration/xps-audio.py status` zeigt den Stand, `doctor` prüft Hardware-ID und sichtbare PipeWire-Knoten lesend; ein Name oder ein sichtbarer Knoten ist kein Nachweis für einen exklusiven Lautsprecherpfad. `install --build "$BUILD"` und `update --build "$BUILD"` legen nach DMI- und PCI-Subsystem-Prüfung nur das LV2 in `$XDG_DATA_HOME/xps-audio/xps9520-staged.lv2` (Standard `$HOME/.local/share`). Die interne Sicherung erhält bei einem fehlgeschlagenen Austausch das vorherige Paket; fremde Ziele werden nicht überschrieben. `uninstall` entfernt nur dieses eigene Paket. `disable` ändert nichts am gewöhnlichen Ton, weil `enable` ohne verifizierten Lautsprecherpfad absichtlich fehlschlägt. Keine PipeWire-/WirePlumber-Benutzerdatei wird geschrieben, und es gibt noch keinen Autostart.

Im isolierten Test werden Standardstreams beim Wechsel zwischen simulierten Lautsprechern und Kopfhörern umgehängt; Bluetooth, HDMI und USB bleiben direkt. Ausfall des Lautsprecherziels, WirePlumber-Neustart und fehlendes Plugin sind als getrennte Tests abgedeckt. Das belegt keine physische Trennung: Auf dem XPS teilen sich Lautsprecher und Klinke den analogen Sink. [Routing-Untersuchung](integration/ROUTING-INVESTIGATION.md) dokumentiert den bevorzugten Ansatz mit exklusiven Stereo-Profilen, [Codec-Untersuchung](research/alc289-dac-routing.md) den separaten Vierkanal-Forschungspfad.

Nächster freizugebender Schritt: ein reversibler Routing-Pilot unter Kubuntu mit unveränderter Standard-Rückfallkonfiguration. Zuerst ohne DSP prüfen, ob der Klinkenwechsel einen wirklich exklusiven Lautsprecherpfad erhält (einschließlich laufender Wiedergabe, Neustart und Standby). Danach erst ein leiser Test mit DSP, KDE-Lautstärke/Mute, USB/Bluetooth/HDMI, EasyEffects-Umgehung und vollständigem Rückbau. Der Labortest verwendet einen festen DSP-`volume`-Wert; die Anbindung an KDE und der gemeinsame Hörvergleich stehen aus. Kernel- oder Verstärkeränderungen sind für diesen Stereo-Piloten nicht vorgesehen.

## Quellstand und Versionshistorie

`source-history.bundle` enthält den privaten Git-Quellstand (`phase3-offline-v1`), einschließlich des für den Build erforderlichen Parameter-JSON. Aus ihm lässt sich mit `git clone --branch main source-history.bundle xps9520-source` ein normales Arbeitsrepository wiederherstellen. Kein `.git`-Verzeichnis im synchronisierten Forschungsbaum, keine Mess-WAVs, Treiberexports oder kompilierten Dateien im Bundle. `make compare` im ausgecheckten Stand braucht zusätzlich die zwei vorhandenen Messordner aus dem Projekt.

## Lizenzstand

Der mitgelieferte LV2-API-Header trägt die Erlaubnis in [`engine/vendor/LV2-COPYING`](engine/vendor/LV2-COPYING). Die implementierte C-/Python-Logik enthält keine Windows-Binärdateien und ist getrennt von den aus Herstellerdaten extrahierten Originalparametern. Für die eigenen Projektquellen ist hier keine Veröffentlichungslizenz festgelegt; für Originalparameter ist keine Weiterverbreitungserlaubnis belegt. Bis zur Klärung bleiben Quellen, Parameter und daraus generierte Builds im privaten Projekt. Drittabhängigkeiten aus der Distribution behalten ihre eigenen Lizenzen.

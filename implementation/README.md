# XPS 15 9520: nativer Stereo-DSP

**Status: auf dem XPS 15 9520 (Kubuntu 26.04, PipeWire 1.6.2) im Alltag aktiv seit 2026-12-02; Hörtest bestanden.** Einrichten pro Benutzer ohne Root mit `integration/xps-audio.py install … && … enable`, abschalten mit `disable`. `integration/speaker-filter.conf` ist die gemeinsame Filter-Chain-Vorlage; sie darf nicht auf `analog-stereo` zeigen, weil dieser Ausgang auch den Klinkenkopfhörer speist.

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
| 8 | Kompressor / Leveler | Extrahierte Parameter als Ausgangspunkt; Kennlinie, Zeitverhalten und begrenzte Anhebung sind Annäherungen. Unbekannte 9 dB IVolume-Makeup nicht übernommen; stattdessen Pegelanhebung `makeup` (Port 9, 0–30 dB, Standard 0, in den Konfigurationen 26 dB nach Hörtest) **nach** dem Lautsprecherschutz, gefolgt von einem Look-ahead-Limiter (1,5 ms, −3 dBFS) und einer Dauerpegel-Grenze (300-ms-RMS: Vollband ≤ −13 dBFS, Bass ≤ −18 dBFS; Linux ohne DSP bei 100 % als Obergrenze). |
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

`python3 integration/xps-audio.py status` zeigt den Stand, `doctor` prüft Hardware-ID und sichtbare PipeWire-Knoten. `install --build "$BUILD" --spa-lv2 DATEI --spa-version VERSION` legt nach DMI-/PCI-Prüfung das LV2 und eine Kopie des LV2-Hosts (`libspa-filter-graph-plugin-lv2.so` aus `libspa-0.2-modules-extra` derselben Version) in `$XDG_DATA_HOME/xps-audio/`. `enable` schreibt, ohne Root, nur eigene markierte Dateien (`# xps-audio owned`): Kartenprofil mit getrennten Endpunkten Lautsprecher/Kopfhörer (`~/.config/alsa-card-profile/mixer/…`, WirePlumber-Regel `90-nova-xps9520.conf`), den DSP als eigenen PipeWire-Client (`nova-xps-dsp.service`, Smart-Filter nur vor `alsa_output.pci-0000_00_1f.3.nova-speaker`), parkt den EasyEffects-Autostart und startet WirePlumber neu. Der Starter verweigert bei abweichender `libspa-0.2-modules`-Version (dann Lautsprecher ohne DSP). `disable` entfernt genau diese Dateien, stellt EasyEffects wieder her und startet WirePlumber neu. `integration/desktop/preflight-desktop.sh` prüft das Ganze hardwarefrei auf dem XPS.

Im isolierten Test werden Standardstreams beim Wechsel zwischen simulierten Lautsprechern und Kopfhörern umgehängt; Bluetooth, HDMI und USB bleiben direkt. Ausfall des Lautsprecherziels, WirePlumber-Neustart und fehlendes Plugin sind als getrennte Tests abgedeckt. Das belegt keine physische Trennung: Auf dem XPS teilen sich Lautsprecher und Klinke den analogen Sink. [Routing-Untersuchung](integration/ROUTING-INVESTIGATION.md) dokumentiert den bevorzugten Ansatz mit exklusiven Stereo-Profilen, [Codec-Untersuchung](research/alc289-dac-routing.md) den separaten Vierkanal-Forschungspfad.

Der [ACP-Pilot ohne DSP](integration/phase4-pilot/README.md) zeigte am XPS je einen erwarteten Sink mit und ohne Klinke. Ein falscher Rückbau-Port ist geklärt: Der Desktop erkennt die Klinke nicht, WirePlumber stellt daher nur gespeicherte Ports wieder her. `silent-pass.py` setzt den Ausgangszustand jetzt ausdrücklich zurück; zwei Läufe ohne Klinke sind verifiziert. Klinkenwechsel bei Wiedergabe und Suspend/Resume bleiben ungeprüft; die Sperre für den geteilten Analog-Sink bleibt aktiv.

`make check-host-volume` (zusätzlich `pipewire-pulse` und `pactl`) prüft im privaten Testgraphen den von KDE genutzten PulseAudio-kompatiblen Steuerweg: DSP-Kurve und exakt eine Pegelskalierung je Kanal, Balance und Stumm/Ein bei laufender Wiedergabe. Die KDE-Oberfläche und die Pegelkette am XPS sind noch nicht validiert. Der leise Hörvergleich folgt erst nach Nachweis der Trennung und mit gesonderter Freigabe. Kernel- oder Verstärkeränderungen sind für diesen Stereo-Piloten nicht vorgesehen.

## Quellstand und Versionshistorie

`source-history.bundle` enthält den privaten Git-Quellstand (`phase3-offline-v1`), einschließlich des für den Build erforderlichen Parameter-JSON. Aus ihm lässt sich mit `git clone --branch main source-history.bundle xps9520-source` ein normales Arbeitsrepository wiederherstellen. Kein `.git`-Verzeichnis im synchronisierten Forschungsbaum, keine Mess-WAVs, Treiberexports oder kompilierten Dateien im Bundle. `make compare` im ausgecheckten Stand braucht zusätzlich die zwei vorhandenen Messordner aus dem Projekt.

## Lizenzstand

Der mitgelieferte LV2-API-Header trägt die Erlaubnis in [`engine/vendor/LV2-COPYING`](engine/vendor/LV2-COPYING). Die implementierte C-/Python-Logik enthält keine Windows-Binärdateien und ist getrennt von den aus Herstellerdaten extrahierten Originalparametern. Für die eigenen Projektquellen ist hier keine Veröffentlichungslizenz festgelegt; für Originalparameter ist keine Weiterverbreitungserlaubnis belegt. Bis zur Klärung bleiben Quellen, Parameter und daraus generierte Builds im privaten Projekt. Drittabhängigkeiten aus der Distribution behalten ihre eigenen Lizenzen.

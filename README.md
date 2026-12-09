# Replay Buffer

Instant-Replay-Clips vom Bildschirm (Windows) mit minimalem FPS-Verlust.
Der Bildschirm wird dauerhaft in einen Ringpuffer aufgenommen und per GPU-Encoder (NVENC / AMF / QuickSync) kodiert.
Per Hotkey speicherst du die letzten Sekunden als MP4, ohne Neu-Kodierung.

## Funktionen
- Hardware-Encoding, Bilder bleiben möglichst auf der GPU
- Einstellbar: Encoder, FPS, Auflösung, Bitrate, Replay-Länge, Monitor, Audio-Gerät, Speicherordner
- Hotkey per Tastendruck festlegbar
- Automatische Fallback-Modi, falls die schnelle Aufnahme auf deinem System nicht geht

## Installation
1. `ReplayBuffer.exe` aus den [Releases](../../releases) herunterladen.
2. [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) (Version 6.0 oder neuer, "essentials" reicht) herunterladen und `ffmpeg.exe` in denselben Ordner legen.
3. `ReplayBuffer.exe` starten, Einstellungen wählen, "Puffer starten".

## Selbst bauen
`Einrichten.bat` doppelklicken. Die Datei installiert bei Bedarf Python, lädt ffmpeg und baut die exe.
Oder direkt per Python: `python replay_buffer.py` (Python 3.9+, ffmpeg.exe daneben oder im PATH).

## Hinweise
- Nur Windows 10/11.
- Die letzten bis zu 2 Sekunden vor dem Hotkey fehlen im Clip (Segmentlänge).
- Dieses Programm enthält kein ffmpeg. ffmpeg steht unter eigener Lizenz.

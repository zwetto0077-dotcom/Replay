"""
Replay Buffer - Instant-Replay-Clips vom Bildschirm (Windows)

Funktionsweise:
- ffmpeg nimmt per Desktop Duplication (ddagrab) auf und kodiert mit dem
  Hardware-Encoder der GPU (NVENC / AMF / QuickSync). Die Frames bleiben
  dabei auf der GPU, die CPU wird kaum belastet.
- Das Video wird in 2-Sekunden-Segmente (.ts) geschrieben. Alte Segmente
  werden laufend geloescht -> Ringpuffer.
- Per Hotkey werden die letzten N Sekunden ohne Neu-Kodierung (-c copy)
  zu einer MP4 zusammengefuegt.

Voraussetzungen:
- Windows 10/11, Python 3.9+ (nur Standardbibliothek, tkinter ist dabei)
- ffmpeg 6.0+ (Full-Build, z.B. gyan.dev) als ffmpeg.exe neben diesem
  Skript oder im PATH
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import ctypes
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# Als .exe (PyInstaller) liegen Config und ffmpeg.exe neben der exe, nicht im Temp-Ordner.
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "replay_config.json"
BUFFER_DIR = Path(tempfile.gettempdir()) / "ReplayBuffer"
SEGMENT_SECONDS = 2

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY = 0x00004000

MODIFIER_KEYSYMS = {
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
    "Meta_L", "Meta_R", "Caps_Lock", "Num_Lock", "Win_L", "Win_R",
}

# Aufnahme-Modi: bei Fehlern probiert das Programm automatisch den naechsten.
MODE_NAMES = ["GPU direkt (ddagrab)", "ddagrab mit CPU-Kopie", "GDI-Fallback"]
LAST_MODE = len(MODE_NAMES) - 1

RESOLUTIONS = ["Nativ", "1920x1080", "1280x720", "854x480"]
ENCODER_CANDIDATES = [
    "h264_nvenc", "hevc_nvenc", "h264_amf", "hevc_amf",
    "h264_qsv", "hevc_qsv", "libx264",
]

DEFAULT_CONFIG = {
    "encoder": "h264_nvenc",
    "fps": 60,
    "resolution": "Nativ",
    "bitrate_kbps": 12000,
    "replay_seconds": 30,
    "hotkey": "F9",
    "output_dir": str(Path.home() / "Videos" / "Clips"),
    "monitor": 0,
    "draw_mouse": True,
    "audio_device": "",
    "autostart": False,
}


# --------------------------------------------------------------------------
# ffmpeg-Hilfsfunktionen
# --------------------------------------------------------------------------

def find_ffmpeg():
    local = APP_DIR / "ffmpeg.exe"
    if local.exists():
        return str(local)
    return shutil.which("ffmpeg")


def run_quiet(args):
    """Fuehrt ein Kommando aus und liefert stdout+stderr als Text."""
    result = subprocess.run(
        args, capture_output=True, text=True, errors="replace",
        creationflags=CREATE_NO_WINDOW, timeout=20,
    )
    return result.stdout + result.stderr


def list_encoders(ffmpeg):
    out = run_quiet([ffmpeg, "-hide_banner", "-encoders"])
    return [e for e in ENCODER_CANDIDATES if re.search(rf"\b{e}\b", out)]


def list_audio_devices(ffmpeg):
    out = run_quiet([ffmpeg, "-hide_banner", "-list_devices", "true",
                     "-f", "dshow", "-i", "dummy"])
    return re.findall(r'"([^"]+)"\s+\(audio\)', out)


def screen_size():
    user32 = ctypes.windll.user32
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def build_ffmpeg_cmd(ffmpeg, cfg, mode=0):
    fps = int(cfg["fps"])
    bitrate = int(cfg["bitrate_kbps"])
    encoder = cfg["encoder"]
    gop = fps * SEGMENT_SECONDS  # Keyframe pro Segment -> saubere Schnitte
    mouse = 1 if cfg["draw_mouse"] else 0

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-y"]

    audio = cfg["audio_device"]
    if audio:
        cmd += ["-thread_queue_size", "512", "-f", "dshow", "-i", f"audio={audio}"]

    native = cfg["resolution"] == "Nativ"
    if not native:
        res_w, res_h = cfg["resolution"].split("x")

    if mode == 2:
        # Fallback: GDI-Capture laeuft auf jedem System, braucht aber mehr CPU.
        width, height = screen_size()
        cmd += ["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", str(mouse),
                "-offset_x", "0", "-offset_y", "0", "-video_size", f"{width}x{height}",
                "-i", "desktop"]
        scale = "scale=trunc(iw/2)*2:trunc(ih/2)*2" if native else f"scale={res_w}:{res_h}"
        vf = f"{scale},format=nv12"
    else:
        cmd += ["-f", "lavfi", "-i",
                f"ddagrab=output_idx={int(cfg['monitor'])}:framerate={fps}:draw_mouse={mouse}"]
        # Nativ + GPU-Encoder (Modus 0) = Frames bleiben komplett auf der GPU.
        # Skalierung, CPU-Encoder oder Modus 1 erfordern einen Download in den RAM.
        if mode == 1 or encoder == "libx264" or not native:
            vf = "hwdownload,format=bgra"
            if not native:
                vf += f",scale={res_w}:{res_h}"
            vf += ",format=nv12"
        elif encoder.endswith("_qsv"):
            vf = "hwmap=derive_device=qsv,format=qsv"
        else:
            vf = None
    if vf:
        cmd += ["-vf", vf]

    common = ["-b:v", f"{bitrate}k", "-maxrate", f"{int(bitrate * 1.25)}k",
              "-bufsize", f"{bitrate * 2}k", "-g", str(gop)]
    if encoder.endswith("_nvenc"):
        cmd += ["-c:v", encoder, "-preset", "p3", "-rc", "vbr", "-forced-idr", "1"] + common
    elif encoder.endswith("_amf"):
        cmd += ["-c:v", encoder, "-quality", "speed", "-rc", "vbr_peak"] + common
    elif encoder.endswith("_qsv"):
        cmd += ["-c:v", encoder, "-preset", "veryfast"] + common
    else:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast"] + common

    if audio:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-af", "aresample=async=1"]

    cmd += ["-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
            "-segment_format", "mpegts", "-reset_timestamps", "1",
            str(BUFFER_DIR / "seg_%06d.ts")]
    return cmd


# --------------------------------------------------------------------------
# Globaler Hotkey (Windows RegisterHotKey, keine Zusatzbibliothek)
# --------------------------------------------------------------------------

class GlobalHotkey:
    MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, callback):
        self.callback = callback
        self.thread = None
        self.thread_id = None

    @classmethod
    def parse(cls, text):
        parts = [p.strip().lower() for p in text.split("+") if p.strip()]
        if not parts:
            raise ValueError("Leerer Hotkey")
        mods = 0
        for part in parts[:-1]:
            if part not in cls.MODS:
                raise ValueError(f"Unbekannter Modifier: {part}")
            mods |= cls.MODS[part]
        key = parts[-1]
        if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", key):
            vk = 0x70 + int(key[1:]) - 1
        elif len(key) == 1 and key.isalnum():
            vk = ord(key.upper())
        else:
            raise ValueError(f"Unbekannte Taste: {key}")
        return mods, vk

    def start(self, text):
        mods, vk = self.parse(text)
        self.stop()
        ready = threading.Event()
        result = {}

        def loop():
            user32 = ctypes.windll.user32
            self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
            result["ok"] = bool(user32.RegisterHotKey(None, 1, mods | self.MOD_NOREPEAT, vk))
            ready.set()
            if not result["ok"]:
                return
            msg = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    self.callback()
            user32.UnregisterHotKey(None, 1)

        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()
        ready.wait(2)
        if not result.get("ok"):
            raise OSError("Hotkey konnte nicht registriert werden (evtl. schon belegt).")

    def stop(self):
        if self.thread and self.thread.is_alive() and self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)
            self.thread.join(1)
        self.thread = None
        self.thread_id = None


import ctypes.wintypes  # noqa: E402  (wird erst in GlobalHotkey benoetigt)


# --------------------------------------------------------------------------
# Ringpuffer / Aufnahme
# --------------------------------------------------------------------------

class ReplayBuffer:
    def __init__(self, ffmpeg, log):
        self.ffmpeg = ffmpeg
        self.log = log
        self.proc = None
        self.cfg = None
        self.mode = 0
        self.stderr_file = None
        self.cleaner = None
        self.stop_cleaner = threading.Event()
        self.saving = threading.Lock()

    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, cfg, mode=0):
        if self.running:
            return
        self.cfg = dict(cfg)
        self.mode = mode
        shutil.rmtree(BUFFER_DIR, ignore_errors=True)
        BUFFER_DIR.mkdir(parents=True, exist_ok=True)
        cmd = build_ffmpeg_cmd(self.ffmpeg, self.cfg, mode)
        self.stderr_file = open(BUFFER_DIR / "ffmpeg.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=self.stderr_file,
            creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY,
        )
        self.stop_cleaner.clear()
        self.cleaner = threading.Thread(target=self._cleanup_loop, daemon=True)
        self.cleaner.start()

    def stop(self):
        self.stop_cleaner.set()
        if self.proc:
            if self.proc.poll() is None:
                try:
                    self.proc.stdin.write(b"q")
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    self.proc.kill()
            self.proc = None
        if self.stderr_file:
            self.stderr_file.close()
            self.stderr_file = None

    def last_error(self):
        try:
            text = (BUFFER_DIR / "ffmpeg.log").read_text(encoding="utf-8", errors="replace")
            lines = [l for l in text.strip().splitlines() if l.strip()]
            return "\n".join(lines[-6:])
        except OSError:
            return ""

    def has_segments(self):
        return bool(self._segments())

    def _segments(self):
        return sorted(BUFFER_DIR.glob("seg_*.ts"))

    def _cleanup_loop(self):
        # Behalte genug Segmente fuer die Replay-Laenge plus Reserve.
        while not self.stop_cleaner.wait(SEGMENT_SECONDS):
            keep = math.ceil(self.cfg["replay_seconds"] / SEGMENT_SECONDS) + 3
            if self.saving.locked():
                continue
            for old in self._segments()[:-keep]:
                try:
                    old.unlink()
                except OSError:
                    pass  # wird beim naechsten Durchlauf erneut versucht

    def save_clip(self, done_callback):
        """Fuegt die letzten N Sekunden zu einer MP4 zusammen (ohne Neu-Kodierung)."""
        if not self.running:
            done_callback(None, "Puffer laeuft nicht.")
            return
        threading.Thread(target=self._save_worker, args=(done_callback,), daemon=True).start()

    def _save_worker(self, done_callback):
        with self.saving:
            # Das neueste Segment wird noch geschrieben -> auslassen.
            finished = self._segments()[:-1]
            count = math.ceil(self.cfg["replay_seconds"] / SEGMENT_SECONDS)
            chosen = finished[-count:]
            if not chosen:
                done_callback(None, "Noch keine fertigen Segmente - kurz warten.")
                return
            out_dir = Path(self.cfg["output_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / f"Clip_{datetime.now():%Y-%m-%d_%H-%M-%S}.mp4"
            list_file = BUFFER_DIR / "concat.txt"
            list_file.write_text(
                "".join(f"file '{s.as_posix()}'\n" for s in chosen), encoding="utf-8")
            cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy"]
            if self.cfg["audio_device"]:
                cmd += ["-bsf:a", "aac_adtstoasc"]
            cmd += ["-movflags", "+faststart", str(out_file)]
            result = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                                    creationflags=CREATE_NO_WINDOW)
            if result.returncode != 0:
                done_callback(None, result.stderr.strip() or "ffmpeg-Fehler beim Speichern.")
            else:
                done_callback(out_file, None)


# --------------------------------------------------------------------------
# Oberflaeche
# --------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self, ffmpeg):
        super().__init__()
        self.title("Replay Buffer")
        self.resizable(False, False)
        self.ffmpeg = ffmpeg
        self.cfg = self._load_config()
        self.buffer = ReplayBuffer(ffmpeg, self.log)
        self.failure_log = []
        self.hotkey = GlobalHotkey(lambda: self.after(0, self.save_clip))

        self.encoders = list_encoders(ffmpeg) or ["libx264"]
        self.audio_devices = [""] + list_audio_devices(ffmpeg)
        if self.cfg["encoder"] not in self.encoders:
            self.cfg["encoder"] = self.encoders[0]

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(1000, self._watch_process)
        if self.cfg["autostart"]:
            self.after(300, self.start_buffer)

    # ---- Konfiguration ----
    @staticmethod
    def _load_config():
        cfg = dict(DEFAULT_CONFIG)
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass  # Erststart oder defekte Datei -> Standardwerte
        return cfg

    def _save_config(self):
        CONFIG_FILE.write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")

    # ---- UI ----
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        frame = ttk.Frame(self, padding=10)
        frame.grid()

        self.v_encoder = tk.StringVar(value=self.cfg["encoder"])
        self.v_fps = tk.StringVar(value=str(self.cfg["fps"]))
        self.v_res = tk.StringVar(value=self.cfg["resolution"])
        self.v_bitrate = tk.StringVar(value=str(self.cfg["bitrate_kbps"]))
        self.v_seconds = tk.StringVar(value=str(self.cfg["replay_seconds"]))
        self.v_hotkey = tk.StringVar(value=self.cfg["hotkey"])
        self.v_dir = tk.StringVar(value=self.cfg["output_dir"])
        self.v_monitor = tk.StringVar(value=str(self.cfg["monitor"]))
        self.v_mouse = tk.BooleanVar(value=self.cfg["draw_mouse"])
        self.v_audio = tk.StringVar(value=self.cfg["audio_device"])
        self.v_autostart = tk.BooleanVar(value=self.cfg["autostart"])

        rows = [
            ("Encoder", ttk.Combobox(frame, textvariable=self.v_encoder,
                                     values=self.encoders, state="readonly", width=22)),
            ("FPS", ttk.Combobox(frame, textvariable=self.v_fps,
                                 values=["30", "60", "120", "144"], width=22)),
            ("Aufloesung", ttk.Combobox(frame, textvariable=self.v_res,
                                        values=RESOLUTIONS, state="readonly", width=22)),
            ("Bitrate (kbit/s)", ttk.Combobox(frame, textvariable=self.v_bitrate,
                                              values=["4000", "8000", "12000", "20000", "35000"], width=22)),
            ("Replay-Laenge (s)", ttk.Combobox(frame, textvariable=self.v_seconds,
                                               values=["15", "30", "60", "120", "300"], width=22)),
            ("Hotkey", self._build_hotkey_row(frame)),
            ("Monitor (0 = erster)", ttk.Entry(frame, textvariable=self.v_monitor, width=25)),
            ("Audio-Geraet", ttk.Combobox(frame, textvariable=self.v_audio,
                                          values=self.audio_devices, width=22)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", **pad)
            widget.grid(row=i, column=1, sticky="w", **pad)

        r = len(rows)
        ttk.Label(frame, text="Speicherordner").grid(row=r, column=0, sticky="w", **pad)
        dir_row = ttk.Frame(frame)
        dir_row.grid(row=r, column=1, sticky="w", **pad)
        ttk.Entry(dir_row, textvariable=self.v_dir, width=19).pack(side="left")
        ttk.Button(dir_row, text="...", width=3, command=self._choose_dir).pack(side="left", padx=2)

        ttk.Checkbutton(frame, text="Mauszeiger aufnehmen", variable=self.v_mouse
                        ).grid(row=r + 1, column=0, columnspan=2, sticky="w", **pad)
        ttk.Checkbutton(frame, text="Puffer beim Start automatisch starten", variable=self.v_autostart
                        ).grid(row=r + 2, column=0, columnspan=2, sticky="w", **pad)

        btns = ttk.Frame(frame)
        btns.grid(row=r + 3, column=0, columnspan=2, pady=8)
        self.btn_toggle = ttk.Button(btns, text="Puffer starten", command=self.toggle_buffer)
        self.btn_toggle.pack(side="left", padx=4)
        ttk.Button(btns, text="Clip jetzt speichern", command=self.save_clip).pack(side="left", padx=4)

        self.status = tk.StringVar(value="Gestoppt")
        ttk.Label(frame, textvariable=self.status, wraplength=330, foreground="#555"
                  ).grid(row=r + 4, column=0, columnspan=2, sticky="w", **pad)

    def _build_hotkey_row(self, parent):
        row = ttk.Frame(parent)
        ttk.Entry(row, textvariable=self.v_hotkey, width=16, state="readonly").pack(side="left")
        self.btn_hotkey = ttk.Button(row, text="Festlegen", width=10, command=self._capture_hotkey)
        self.btn_hotkey.pack(side="left", padx=4)
        return row

    def _capture_hotkey(self):
        self._previous_hotkey = self.v_hotkey.get()
        # Der globale Hotkey wuerde die Taste sonst abfangen, bevor das Fenster sie sieht.
        self.hotkey.stop()
        self.v_hotkey.set("Taste druecken ...")
        self.status.set("Druecke die gewuenschte Tastenkombination (Esc = abbrechen).")
        self.btn_hotkey.config(state="disabled")
        self._capture_binding = self.bind("<KeyPress>", self._on_capture_key)
        self.focus_force()

    def _on_capture_key(self, event):
        if event.keysym in MODIFIER_KEYSYMS:
            return  # auf die eigentliche Taste warten
        self.unbind("<KeyPress>", self._capture_binding)
        self.btn_hotkey.config(state="normal")

        new_hotkey = None
        key = event.keysym.lower()
        if key == "escape":
            self.status.set("Abgebrochen.")
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", key) or (len(key) == 1 and key.isalnum()):
            mods = []
            if event.state & 0x4:
                mods.append("ctrl")
            if event.state & 0x20000:
                mods.append("alt")
            if event.state & 0x1:
                mods.append("shift")
            new_hotkey = "+".join(mods + [key])
        else:
            self.status.set("Diese Taste wird nicht unterstuetzt (erlaubt: F1-F24, A-Z, 0-9).")

        self.v_hotkey.set(new_hotkey or self._previous_hotkey)
        if new_hotkey:
            self.status.set(f"Hotkey: {new_hotkey}")
        if self.buffer.running:
            self._reregister_hotkey()

    def _reregister_hotkey(self):
        """Aktiviert den Hotkey sofort, wenn der Puffer schon laeuft."""
        try:
            self.hotkey.start(self.v_hotkey.get())
        except (ValueError, OSError) as err:
            messagebox.showerror("Hotkey", f"{err}\nDer vorherige Hotkey wird wiederhergestellt.")
            self.v_hotkey.set(self._previous_hotkey)
            try:
                self.hotkey.start(self._previous_hotkey)
            except (ValueError, OSError):
                self.status.set("Hotkey inaktiv - bitte neu festlegen.")
            return
        self.cfg["hotkey"] = self.v_hotkey.get()
        self._save_config()

    def _choose_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.v_dir.get())
        if chosen:
            self.v_dir.set(chosen)

    def log(self, text):
        self.after(0, lambda: self.status.set(text))

    # ---- Aktionen ----
    def _read_settings(self):
        try:
            cfg = {
                "encoder": self.v_encoder.get(),
                "fps": int(self.v_fps.get()),
                "resolution": self.v_res.get(),
                "bitrate_kbps": int(self.v_bitrate.get()),
                "replay_seconds": int(self.v_seconds.get()),
                "hotkey": self.v_hotkey.get().strip(),
                "output_dir": self.v_dir.get().strip(),
                "monitor": int(self.v_monitor.get()),
                "draw_mouse": self.v_mouse.get(),
                "audio_device": self.v_audio.get().strip(),
                "autostart": self.v_autostart.get(),
            }
        except ValueError:
            raise ValueError("FPS, Bitrate, Replay-Laenge und Monitor muessen Zahlen sein.")
        if not (1 <= cfg["fps"] <= 240 and cfg["bitrate_kbps"] >= 500
                and SEGMENT_SECONDS * 2 <= cfg["replay_seconds"] <= 600):
            raise ValueError("Wert ausserhalb des erlaubten Bereichs (FPS 1-240, "
                             "Bitrate >= 500, Replay 4-600 s).")
        GlobalHotkey.parse(cfg["hotkey"])  # wirft ValueError bei falschem Format
        return cfg

    def toggle_buffer(self):
        if self.buffer.running:
            self.stop_buffer()
        else:
            self.start_buffer()

    def start_buffer(self):
        try:
            cfg = self._read_settings()
            self.hotkey.start(cfg["hotkey"])
        except (ValueError, OSError) as err:
            messagebox.showerror("Einstellungen", str(err))
            return
        self.cfg = cfg
        self._save_config()
        self.failure_log = []
        self.buffer.start(cfg)
        self.btn_toggle.config(text="Puffer stoppen")
        self.status.set(f"Puffer laeuft - letzte {cfg['replay_seconds']} s, "
                        f"Hotkey {cfg['hotkey']}")

    def stop_buffer(self):
        self.buffer.stop()
        self.hotkey.stop()
        self.btn_toggle.config(text="Puffer starten")
        self.status.set("Gestoppt")

    def save_clip(self):
        self.status.set("Speichere Clip ...")
        self.buffer.save_clip(self._clip_done)

    def _clip_done(self, path, error):
        if error:
            self.log(f"Fehler: {error}")
        else:
            self.log(f"Gespeichert: {path.name}")

    def _watch_process(self):
        # Meldet, wenn ffmpeg unerwartet beendet wurde (z.B. Encoder nicht verfuegbar).
        if self.buffer.proc is not None and not self.buffer.running:
            failed_mode = self.buffer.mode
            self.failure_log.append(f"[{MODE_NAMES[failed_mode]}]\n{self.buffer.last_error()}")
            if not self.buffer.has_segments() and failed_mode < LAST_MODE:
                # Noch nichts aufgenommen -> naechsten Modus probieren.
                self.buffer.stop()
                self.buffer.start(self.cfg, failed_mode + 1)
                self.status.set(f"{MODE_NAMES[failed_mode]} fehlgeschlagen - "
                                f"versuche {MODE_NAMES[failed_mode + 1]} ...")
            else:
                self.stop_buffer()
                messagebox.showerror("ffmpeg beendet",
                                     "Die Aufnahme wurde unerwartet beendet.\n\n"
                                     + "\n\n".join(self.failure_log))
        self.after(1000, self._watch_process)

    def on_close(self):
        self.stop_buffer()
        shutil.rmtree(BUFFER_DIR, ignore_errors=True)
        self.destroy()


def main():
    if sys.platform != "win32":
        print("Dieses Programm nutzt Windows Desktop Duplication und laeuft nur unter Windows.")
        return
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("ffmpeg fehlt",
                             "ffmpeg.exe wurde nicht gefunden.\nLege es neben dieses Skript "
                             "oder in den PATH (Full-Build, Version 6.0 oder neuer).")
        return
    App(ffmpeg).mainloop()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Windows GUI recorder for one speaker; creates a NeMo-style JSONL manifest."""

import csv
import json
import threading
from datetime import date
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
import sounddevice as sd
import soundfile as sf

SR = 16000
CONSENT_TEXT = (
    "Before recording, please confirm:\n\n"
    "• Your voice recordings will be used to train and test a speech-recognition "
    "product that may be sold commercially.\n"
    "• Recordings are stored using a pseudonymous speaker ID and your self-reported accent.\n"
    "• You can ask for your recordings to be deleted at any time.\n"
    "• Do not read real patient or personal health information. Read only the supplied script.\n\n"
    "This is a recording notice, not a legal consent form. Obtain appropriate written "
    "consent separately."
)


def trim_audio(audio, pad=0.25, frame_ms=20, abs_thr=250):
    audio = np.asarray(audio, dtype=np.int16)
    n = int(SR * frame_ms / 1000)
    if len(audio) < n * 3:
        return audio
    usable = audio[: len(audio) // n * n].reshape(-1, n).astype(np.float32)
    rms = np.sqrt(np.mean(usable ** 2, axis=1))
    active = np.where(rms > max(abs_thr, 0.08 * float(rms.max())))[0]
    if not len(active):
        return audio
    start = max(0, int(active[0] * n - pad * SR))
    end = min(len(audio), int((active[-1] + 1) * n + pad * SR))
    return audio[start:end]


def audio_warnings(audio):
    warnings = []
    peak = int(np.max(np.abs(audio.astype(np.int32)))) if len(audio) else 0
    if len(audio) / SR < 1.0:
        warnings.append("Very short recording (under 1 second).")
    if peak > 32000:
        warnings.append("Possible clipping. Move back from the microphone or lower input gain.")
    if peak < 1500:
        warnings.append("Very quiet recording. Move closer or raise microphone input gain.")
    if not len(audio):
        warnings.append("No audio was captured.")
    return warnings


class RecorderApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Single-Speaker Script Recorder")
        self.root.geometry("850x620")
        self.root.minsize(720, 540)

        self.script_path = tk.StringVar()
        self.output_path = tk.StringVar()
        self.speaker_id = tk.StringVar(value="spk01")
        self.accent = tk.StringVar(value="Australian (Sydney)")
        self.device = tk.StringVar()
        self.status = tk.StringVar(value="1. Select the CSV and output folder.  2. Click Load / Resume Script.  3. Start recording.")
        self.progress = tk.StringVar(value="No script loaded")
        self.recording = False
        self.stream = None
        self.frames = []
        self.current_audio = np.zeros(0, dtype=np.int16)
        self.current_row = None
        self.rows = []
        self.todo = []
        self.done = set()
        self.manifest = None
        self.audio_dir = None

        self._build_ui()
        self._load_devices()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_ui(self):
        pad = {"padx": 10, "pady": 5}
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill="both", expand=True)

        files = ttk.LabelFrame(main, text="Recording files", padding=10)
        files.pack(fill="x", **pad)
        self._file_row(files, "Script CSV:", self.script_path, self.choose_script, 0)
        self._file_row(files, "Output folder:", self.output_path, self.choose_output, 1)

        speaker = ttk.LabelFrame(main, text="Speaker profile", padding=10)
        speaker.pack(fill="x", **pad)
        ttk.Label(speaker, text="Speaker ID:").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        ttk.Entry(speaker, textvariable=self.speaker_id, width=22).grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(speaker, text="Accent (self-reported):").grid(row=0, column=2, sticky="w", padx=5)
        ttk.Entry(speaker, textvariable=self.accent, width=32).grid(row=0, column=3, sticky="ew", padx=5)
        speaker.columnconfigure(3, weight=1)

        mic = ttk.LabelFrame(main, text="Microphone", padding=10)
        mic.pack(fill="x", **pad)
        ttk.Label(mic, text="Input device:").pack(side="left", padx=5)
        self.device_box = ttk.Combobox(mic, textvariable=self.device, state="readonly", width=65)
        self.device_box.pack(side="left", fill="x", expand=True, padx=5)
        ttk.Button(mic, text="Refresh", command=self._load_devices).pack(side="left", padx=5)

        # Keep the workflow controls above the sentence panel so they remain visible
        # on smaller laptop screens.
        controls = ttk.LabelFrame(main, text="Recording controls", padding=8)
        controls.pack(fill="x", **pad)
        self.load_btn = ttk.Button(controls, text="Load / Resume Script", command=self.load_script)
        self.load_btn.pack(side="left", padx=3)
        self.start_btn = ttk.Button(controls, text="Start recording", command=self.start_recording, state="disabled")
        self.start_btn.pack(side="left", padx=3)
        self.stop_btn = ttk.Button(controls, text="Stop recording", command=self.stop_recording, state="disabled")
        self.stop_btn.pack(side="left", padx=3)
        self.play_btn = ttk.Button(controls, text="Play", command=self.play_audio, state="disabled")
        self.play_btn.pack(side="left", padx=3)
        self.keep_btn = ttk.Button(controls, text="Keep take", command=self.keep_take, state="disabled")
        self.keep_btn.pack(side="left", padx=3)
        self.redo_btn = ttk.Button(controls, text="Redo", command=self.redo_take, state="disabled")
        self.redo_btn.pack(side="left", padx=3)
        self.skip_btn = ttk.Button(controls, text="Skip", command=self.skip_sentence, state="disabled")
        self.skip_btn.pack(side="left", padx=3)

        ttk.Label(main, textvariable=self.status, wraplength=800).pack(fill="x", padx=10, pady=4)

        script = ttk.LabelFrame(main, text="Read this sentence naturally", padding=10)
        script.pack(fill="both", expand=True, **pad)
        self.counter = ttk.Label(script, text="Sentence 0 of 0")
        self.counter.pack(anchor="w")
        self.sentence = tk.Text(script, height=5, wrap="word", font=("Segoe UI", 15), padx=10, pady=10)
        self.sentence.pack(fill="both", expand=True, pady=8)
        self.sentence.configure(state="disabled")
        self.progress_bar = ttk.Progressbar(script, mode="determinate")
        self.progress_bar.pack(fill="x", pady=4)
        ttk.Label(script, textvariable=self.progress).pack(anchor="w")

    def _file_row(self, parent, label, variable, command, row):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=5, pady=5)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=5, pady=5)
        ttk.Button(parent, text="Browse…", command=command).grid(row=row, column=2, padx=5, pady=5)
        parent.columnconfigure(1, weight=1)

    def _load_devices(self):
        try:
            devices = sd.query_devices()
            self.input_devices = [(i, d["name"]) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
            names = [f"{i}: {name}" for i, name in self.input_devices]
            self.device_box["values"] = names
            if names and (not self.device.get() or self.device.get() not in names):
                self.device.set(names[0])
            if not names:
                self.device.set("")
                self.status.set("No microphone input device was detected.")
        except Exception as exc:
            messagebox.showerror("Microphone error", str(exc))

    def choose_script(self):
        path = filedialog.askopenfilename(filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if path:
            self.script_path.set(path)

    def choose_output(self):
        path = filedialog.askdirectory()
        if path:
            self.output_path.set(path)

    def load_script(self):
        if not self.script_path.get() or not self.output_path.get():
            messagebox.showwarning("Missing paths", "Select both a script CSV and an output folder.")
            return
        if not self.speaker_id.get().strip():
            messagebox.showwarning("Speaker ID required", "Enter a pseudonymous speaker ID.")
            return
        try:
            with open(self.script_path.get(), newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                if not {"id", "text"}.issubset(reader.fieldnames or []):
                    raise ValueError("The CSV must contain columns named 'id' and 'text'.")
                self.rows = list(reader)
            if not self.rows:
                raise ValueError("The CSV contains no sentences.")
            ids = [r["id"] for r in self.rows]
            if any(not x for x in ids) or len(ids) != len(set(ids)):
                raise ValueError("Every row must have a non-empty, unique id.")
            out = Path(self.output_path.get())
            self.audio_dir = out / "audio"
            self.audio_dir.mkdir(parents=True, exist_ok=True)
            self.manifest = out / "manifest.jsonl"
            speakers_file = out / "speakers.json"
            speakers = json.loads(speakers_file.read_text(encoding="utf-8")) if speakers_file.exists() else {}
            sid = self.speaker_id.get().strip()
            if sid not in speakers:
                accepted = messagebox.askyesno("Recording consent", CONSENT_TEXT + "\n\nDoes the speaker agree?")
                if not accepted:
                    self.status.set("Consent was not provided. Recording has not started.")
                    return
                speakers[sid] = {
                    "accent": self.accent.get().strip() or "unspecified",
                    "consent_yes": True,
                    "date": str(date.today())
                }
                speakers_file.write_text(json.dumps(speakers, indent=2, ensure_ascii=False), encoding="utf-8")
            self.done = set()
            if self.manifest.exists():
                with self.manifest.open(encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            self.done.add(json.loads(line)["id"])
            self.todo = [r for r in self.rows if r["id"] not in self.done]
            self.progress_bar["maximum"] = len(self.rows)
            self.progress_bar["value"] = len(self.done)
            self.progress.set(f"{len(self.done)} already recorded; {len(self.todo)} remaining.")
            self._show_next()
            self.status.set("Script loaded. Press Start recording when ready.")
        except Exception as exc:
            messagebox.showerror("Could not load script", str(exc))

    def _show_next(self):
        if not self.todo:
            self.current_row = None
            self._set_sentence("All sentences in this script have been processed.")
            self.counter.config(text="Finished")
            self.start_btn.config(state="disabled")
            self._set_take_controls(False)
            self.status.set("Finished this script. Recordings and manifest have been saved.")
            return
        self.current_row = self.todo[0]
        index = len(self.done) + 1
        self.counter.config(text=f"Sentence {index} of {len(self.rows)}")
        self._set_sentence(self.current_row["text"])
        self.current_audio = np.zeros(0, dtype=np.int16)
        self.start_btn.config(state="normal")
        self._set_take_controls(False)

    def _set_sentence(self, text):
        self.sentence.configure(state="normal")
        self.sentence.delete("1.0", "end")
        self.sentence.insert("1.0", text)
        self.sentence.configure(state="disabled")

    def _set_take_controls(self, enabled):
        state = "normal" if enabled else "disabled"
        for btn in (self.play_btn, self.keep_btn, self.redo_btn, self.skip_btn):
            btn.config(state=state)

    def start_recording(self):
        if not self.current_row or self.recording:
            return
        try:
            dev_text = self.device.get()
            device_id = int(dev_text.split(":", 1)[0]) if dev_text else None
            self.frames = []
            def callback(indata, frames, time_info, status):
                self.frames.append(indata.copy())
            self.stream = sd.InputStream(
                samplerate=SR, channels=1, dtype="int16", device=device_id, callback=callback
            )
            self.stream.start()
            self.recording = True
            self.start_btn.config(state="disabled")
            self.stop_btn.config(state="normal")
            self.status.set("Recording… Read the sentence naturally, then press Stop recording.")
        except Exception as exc:
            self.stream = None
            messagebox.showerror("Recording error", str(exc))

    def stop_recording(self):
        if not self.recording:
            return
        try:
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.recording = False
            raw = np.concatenate(self.frames, axis=0)[:, 0] if self.frames else np.zeros(0, dtype=np.int16)
            self.current_audio = trim_audio(raw)
            warnings = audio_warnings(self.current_audio)
            self.stop_btn.config(state="disabled")
            self.start_btn.config(state="normal")
            self._set_take_controls(bool(len(self.current_audio)))
            self.status.set(" ".join("Warning: " + w for w in warnings) or
                            f"Take captured ({len(self.current_audio) / SR:.1f} seconds). Choose Play, Keep, or Redo.")
        except Exception as exc:
            self.recording = False
            self.stop_btn.config(state="disabled")
            messagebox.showerror("Recording error", str(exc))

    def play_audio(self):
        if len(self.current_audio):
            audio = self.current_audio.copy()
            def play():
                try:
                    sd.play(audio, SR)
                    sd.wait()
                except Exception as exc:
                    self.root.after(0, lambda: messagebox.showerror("Playback error", str(exc)))
            threading.Thread(target=play, daemon=True).start()

    def keep_take(self):
        if self.current_row is None or not len(self.current_audio):
            return
        warnings = audio_warnings(self.current_audio)
        if warnings and not messagebox.askyesno("Audio quality warning", "\n".join(warnings) + "\n\nKeep this take anyway?"):
            return
        row = self.current_row
        path = self.audio_dir / f"{row['id']}.wav"
        sf.write(str(path), self.current_audio, SR, subtype="PCM_16")
        manifest_row = {
            "id": row["id"],
            "audio_filepath": str(path.resolve()),
            "duration": round(len(self.current_audio) / SR, 3),
            "text": row["text"],
            "speaker": self.speaker_id.get().strip(),
            "accent": self.accent.get().strip() or "unspecified",
            "source": "drugrec",
            "drug": row.get("drug", ""),
            "kind": row.get("kind", "")
        }
        with self.manifest.open("a", encoding="utf-8") as f:
            f.write(json.dumps(manifest_row, ensure_ascii=False) + "\n")
        self.done.add(row["id"])
        self.todo.pop(0)
        self.progress_bar["value"] = len(self.done)
        self.progress.set(f"{len(self.done)} recorded; {len(self.todo)} remaining.")
        self.status.set(f"Saved {path.name}")
        self._show_next()

    def redo_take(self):
        self.current_audio = np.zeros(0, dtype=np.int16)
        self._set_take_controls(False)
        self.start_btn.config(state="normal")
        self.status.set("Previous take discarded. Press Start recording to try again.")

    def skip_sentence(self):
        if self.current_row is None:
            return
        self.todo.pop(0)
        self.status.set("Sentence skipped. It has not been added to the manifest.")
        self._show_next()

    def close(self):
        if self.recording:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        try:
            sd.stop()
        except Exception:
            pass
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except Exception:
        pass
    RecorderApp(root)
    root.mainloop()

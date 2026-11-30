# Single-Speaker Script Recorder (Windows)

A Windows desktop GUI for recording one speaker reading a CSV script. It saves 16 kHz, mono, 16-bit WAV files and appends a NeMo-style `manifest.jsonl`.

## 1. CSV format

The CSV must contain at least these columns:

```csv
id,text,drug,kind
0001,"Please tell me which medicines you are currently taking.",example,script
0002,"I have been taking the medication every morning.",example,script
```

`id` and `text` are required. `drug` and `kind` are optional and are copied into the manifest when present. IDs must be unique and non-empty.

## 2. Run from Python

Install Python 3.10 or newer from https://www.python.org/downloads/windows/ and select **Add Python to PATH** during installation.

Open Command Prompt in this folder and run:

```bat
py -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python speaker_recorder.py
```

If microphone access is blocked, enable microphone access in Windows Settings > Privacy & security > Microphone.

## 3. Build a standalone EXE

With the virtual environment activated:

```bat
build_windows.bat
```

The executable will be created at `dist\SingleSpeakerRecorder.exe`. Copy that EXE to the Windows machine where it will be used. Windows may show a SmartScreen warning because the EXE is not code-signed.

## 4. Using the application

1. Select the script CSV and output folder.
2. Enter a pseudonymous speaker ID and the speaker's self-reported accent.
3. Select the microphone.
4. Press **Load script** and review the consent notice.
5. Press **Start recording**, read the sentence, then press **Stop recording**.
6. Play the take, keep it, redo it, or skip the sentence.
7. The app resumes from the manifest on the next launch when the same output folder is selected.

Output layout:

```text
output-folder/
  speakers.json
  manifest.jsonl
  audio/
    0001.wav
    0002.wav
```

The manifest stores absolute audio paths, matching the original script's behaviour. If the output folder is moved later, update those paths before using the manifest elsewhere.

## Consent and privacy

The in-app notice is only a confirmation prompt, not a legally reviewed consent form. Obtain and retain a separate written consent form covering commercial model training/evaluation, retention, withdrawal and deletion. Use only the supplied script; never record real patient information. Restrict access to the output folder and back it up securely.

## Notes

- Audio is captured at 16 kHz, mono, signed 16-bit PCM.
- The app trims leading/trailing silence while retaining approximately 250 ms of padding.
- Skipped sentences are not marked complete, so they will appear again when the script is reloaded.
- The speaker profile is stored once in `speakers.json`. The application is designed for one speaker per output folder.

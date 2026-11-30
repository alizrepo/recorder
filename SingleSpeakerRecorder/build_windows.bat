@echo off
setlocal
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
py -m pip install pyinstaller
py -m PyInstaller --noconfirm --clean --onefile --windowed --name SingleSpeakerRecorder --collect-all sounddevice --collect-all soundfile speaker_recorder.py
echo.
echo Build complete. EXE: dist\SingleSpeakerRecorder.exe
pause

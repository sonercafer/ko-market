@echo off
rem Tek dosya KOUpgrade.exe uretir (acilirken otomatik yonetici izni ister).
cd /d "%~dp0"
python -m pip install -q -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --uac-admin --name KOUpgrade ^
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 app.py
echo.
echo Hazir: dist\KOUpgrade.exe
pause

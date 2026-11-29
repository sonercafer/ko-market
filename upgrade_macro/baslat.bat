@echo off
cd /d "%~dp0"
pip install -r requirements.txt >nul
echo.
echo  python upgrade_macro.py calibrate
echo  python upgrade_macro.py check --hover
echo  python upgrade_macro.py run --slots 1-20 --start 0 --target 7
echo.
cmd /k

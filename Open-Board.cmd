@echo off
setlocal
cd /d "%~dp0"
python -I -B -S -X utf8 "%~dp0tools\paperclip\manage.py" open
if errorlevel 1 pause

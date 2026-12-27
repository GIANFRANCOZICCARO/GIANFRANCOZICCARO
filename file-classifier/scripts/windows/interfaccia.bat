@echo off
setlocal

call "%~dp0_setup.bat"
if errorlevel 1 exit /b 1

rem Usa pythonw.exe (se presente nell'ambiente virtuale) per aprire
rem l'interfaccia grafica senza una finestra nera di terminale dietro.
set "VENV_PYTHONW=%VENV_PYTHON:python.exe=pythonw.exe%"

if exist "%VENV_PYTHONW%" (
    start "" "%VENV_PYTHONW%" -m file_classifier.gui
) else (
    start "" "%VENV_PYTHON%" -m file_classifier.gui
)

endlocal

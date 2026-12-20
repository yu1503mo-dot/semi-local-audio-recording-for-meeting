@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto existing
if exist "%USERPROFILE%\AppData\Local\Python\pythoncore-3.14-64\python.exe" goto manager
if exist "%LocalAppData%\Programs\Python\Python314\python.exe" goto classic
py -3.14 -c "import tkinter" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys,tkinter;sys.exit(sys.version_info[:2]!=(3,14))" >nul 2>&1
if errorlevel 1 goto missing
python install.py %*
goto done
:launcher
py -3.14 install.py %*
goto done
:manager
"%USERPROFILE%\AppData\Local\Python\pythoncore-3.14-64\python.exe" install.py %*
goto done
:classic
"%LocalAppData%\Programs\Python\Python314\python.exe" install.py %*
goto done
:existing
".venv\Scripts\python.exe" install.py %*
goto done
:missing
echo Install Python 3.14 x64 with Tcl/Tk from https://www.python.org/downloads/windows/
pause
exit /b 1
:done
if errorlevel 1 goto failed
echo Setup complete. Double-click Start.cmd to launch.
if "%~1"=="--check" exit /b 0
pause
exit /b 0
:failed
echo Setup failed. See the error above.
if not "%~1"=="--check" pause
exit /b 1

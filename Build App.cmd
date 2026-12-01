@echo off
setlocal
pushd "%~dp0"

set "PYTHON="
set "PYTHON_ARGS="
py -3.12 -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>nul
set "PYTHON_STATUS=%ERRORLEVEL%"
if "%PYTHON_STATUS%"=="0" (
  set "PYTHON=py"
  set "PYTHON_ARGS=-3.12"
)
if not defined PYTHON (
  python -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>nul
  if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
  echo Python 3.12 was not found. Install Python 3.12 or its py launcher.
  popd
  pause
  exit /b 1
)

if exist "%~dp0..\.build-tools\PyInstaller\__init__.py" (
  set "PYTHONPATH=%~dp0..\.build-tools;%PYTHONPATH%"
)

"%PYTHON%" %PYTHON_ARGS% -c "import PyInstaller, PIL, reportlab" >nul 2>nul
if errorlevel 1 (
  echo Build dependencies are missing. Install them with:
  echo "%PYTHON%" %PYTHON_ARGS% -m pip install -r requirements-build.txt
  popd
  pause
  exit /b 1
)

"%PYTHON%" %PYTHON_ARGS% -m PyInstaller --noconfirm --clean --distpath "%~dp0." --workpath "%TEMP%\SynergyPlantTagStudio-build" "%~dp0Synergy Plant Tag Studio.spec"
set "BUILD_RESULT=%ERRORLEVEL%"
popd
if not "%BUILD_RESULT%"=="0" pause
exit /b %BUILD_RESULT%

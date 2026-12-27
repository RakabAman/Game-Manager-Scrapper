@echo off
setlocal
cd /d "%~dp0"

rem Usage:  build.bat                  asks which type
rem         build.bat onefile|onedir   single exe (main.spec) or folder (main_onedir.spec)
rem         add "debug" to get a console window that shows start-up errors
rem The build holds no IGDB keys: they are read from config.ini next to the exe.
set TYPE=
set GM_CONSOLE=
for %%A in (%*) do call :read_option %%A

if defined TYPE goto have_type
echo Build type?
echo   F = One file   (single exe, slower start)
echo   D = One folder (faster start, copy the whole folder)
choice /c FD /n /m "Choose F or D: "
if errorlevel 2 goto type_dir
set TYPE=onefile
goto have_type
:type_dir
set TYPE=onedir
:have_type

if /i "%TYPE%"=="onedir" (set SPEC=main_onedir.spec) else (set SPEC=main.spec)
if /i "%TYPE%"=="onedir" (set OUT=dist\GameManager\GameManager.exe) else (set OUT=dist\GameManager.exe)
if /i "%TYPE%"=="onedir" (set OUTDIR=dist\GameManager) else (set OUTDIR=dist)
if not exist "%SPEC%" (
    echo %SPEC% not found.
    exit /b 1
)
echo.
echo Building %TYPE% with %SPEC%

py -m PyInstaller --clean --noconfirm %SPEC%
if errorlevel 1 (
    echo BUILD FAILED.
    exit /b 1
)
rem theme.ini sits next to the exe, like config.ini
if exist theme.ini (
    copy /y theme.ini "%OUTDIR%\" >nul
    echo Copied theme.ini to %OUTDIR%
) else (
    echo theme.ini not found, so it was not copied.
)
echo.
echo Build finished: %OUT%
exit /b 0

:read_option
if /i "%~1"=="onefile" set TYPE=onefile
if /i "%~1"=="onedir" set TYPE=onedir
if /i "%~1"=="debug" set GM_CONSOLE=1
exit /b 0

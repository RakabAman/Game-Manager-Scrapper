@echo off
setlocal
cd /d "%~dp0"

rem If an earlier build was interrupted, put the original files back first
if exist build_backup\scraping.py call :restore

mkdir build_backup
copy /y scraping.py build_backup\ >nul
if errorlevel 1 goto failed
copy /y config.py build_backup\ >nul
if errorlevel 1 goto failed

rem Remove the built-in IGDB keys from the copies PyInstaller will read
py strip_igdb_keys.py scraping.py config.py
if errorlevel 1 goto failed

py -m PyInstaller --clean main.spec
if errorlevel 1 goto failed

call :restore
echo.
echo Build finished. The exe has no built-in IGDB keys; your source files are unchanged.
exit /b 0

:failed
call :restore
echo.
echo BUILD FAILED. Your source files were restored.
exit /b 1

:restore
copy /y build_backup\scraping.py scraping.py >nul
copy /y build_backup\config.py config.py >nul
rmdir /s /q build_backup
exit /b 0

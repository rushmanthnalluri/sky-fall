@echo off
setlocal
rem A checkout must never silently open a different, previously installed version.
if exist "%~dp0src\skyfall\__main__.py" (
 if not exist "%~dp0.venv\Scripts\pythonw.exe" goto missing
 if not exist "%~dp0clients\target\release\skyfall-surface.exe" goto missing
 set "PYTHONPATH=%~dp0src"
 set "PYTHONNOUSERSITE=1"
 start "" /D "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" -P -m skyfall
 exit /b
)
if exist "%~dp0build\v2\output\Skyfall\Skyfall.exe" (
 start "" "%~dp0build\v2\output\Skyfall\Skyfall.exe"
 exit /b
)
if exist "%ProgramFiles%\Skyfall\Skyfall.exe" (
 start "" "%ProgramFiles%\Skyfall\Skyfall.exe"
 exit /b
)
:missing
echo This Skyfall source folder needs its Python environment and Windows helper.
echo See README.md for setup. A previously installed copy may be an older version.
echo Open the Windows x64 MSI from a trusted Skyfall build, then choose Skyfall from Start.
if exist "%~dp0dist\Skyfall-2.0.0-x64.msi" echo A local installer is in the dist folder. Check its source before running it.
echo This source folder alone does not include the Windows runtime.
pause
exit /b 1

@echo off
setlocal
if exist "%ProgramFiles%\Skyfall\Skyfall.exe" (
 start "" "%ProgramFiles%\Skyfall\Skyfall.exe"
 exit /b
)
if exist "%~dp0build\v2\output\Skyfall\Skyfall.exe" (
 start "" "%~dp0build\v2\output\Skyfall\Skyfall.exe"
 exit /b
)
echo Install Skyfall from the Windows x64 MSI first.
exit /b 1

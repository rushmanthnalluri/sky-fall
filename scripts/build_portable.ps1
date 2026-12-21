# Build only from the existing Windows environment. No downloads, signing or install.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$python = "$PWD\.venv\Scripts\python.exe"
$helper = "$PWD\clients\target\release\skyfall-surface.exe"
$speech = "$PWD\.tools\voice\vosk-model-small-en-us-0.15"
foreach ($inputFile in @($python, $helper, "$speech\am\final.mdl", "$PWD\LICENSE")) {
    if (!(Test-Path -LiteralPath $inputFile -PathType Leaf)) { throw "Missing local input $inputFile" }
}
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$work = "$PWD\build\portable-$stamp"
$output = "$PWD\dist\portable-$stamp"
New-Item -ItemType Directory -Path $work, $output | Out-Null
$hash = (Get-FileHash -LiteralPath $helper -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$work\skyfall_manifest.py" -Value "SHA256='$hash'" -Encoding ascii
$env:PYTHONPATH = "$PWD\src;$work"
$env:PYTHONUTF8 = '1'
& $python -m PyInstaller --windowed --noupx --log-level WARN --name Skyfall --paths src --paths $work `
    --specpath $work --workpath "$work\cache" --distpath $output --collect-binaries vosk `
    --hidden-import _cffi_backend --hidden-import win32timezone --copy-metadata google-genai --copy-metadata keyring --hidden-import keyring.backends.Windows `
    --add-data "$speech;speech" --add-binary "$helper;." `
    --add-data "$PWD\src\skyfall\desktop\*.qss;skyfall/desktop" `
    --add-data "$PWD\src\skyfall\desktop\*.svg;skyfall/desktop" `
    --add-data "$PWD\LICENSE;." src/skyfall/__main__.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with $LASTEXITCODE" }
$bundled = "$output\Skyfall\_internal\skyfall-surface.exe"
if ((Get-FileHash -LiteralPath $bundled).Hash -ne $hash) { throw 'Bundled helper mismatch' }
Write-Output "$output\Skyfall\Skyfall.exe"

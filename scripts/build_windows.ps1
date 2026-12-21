param([switch]$Development,[string]$Thumbprint=$env:SKYFALL_SIGNING_CERT)
$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
function Assert-Exit { if($LASTEXITCODE){throw "Build command failed ($LASTEXITCODE)"} }
function Protect-Artifact([string]$File) {
    if ($Development) {return}
    if (!$Thumbprint){throw "Release requires a trusted code signing certificate"}
    signtool sign /sha1 $Thumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $File
    Assert-Exit
    signtool verify /pa $File
    Assert-Exit
}
if (!$Development -and !$Thumbprint){throw "Release requires a trusted code signing certificate"}
$model=".tools/voice/vosk-model-small-en-us-0.15"
if (!(Test-Path "$model/am/final.mdl")){
    New-Item -Force -ItemType Directory .tools/voice | Out-Null
    Invoke-WebRequest 'https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip' -OutFile .tools/voice.zip
}
if ((Get-FileHash .tools/voice.zip).Hash -ne "30F26242C4EB449F948E42CB302DD7A686CB29A3423A8367F99FF41780942498"){throw "Offline model digest mismatch"}
Expand-Archive .tools/voice.zip .tools/voice -Force
$env:PYTHONPATH="$PWD\src;$PWD\build\v2"
$env:PYTHONUTF8="1"
cargo build --manifest-path clients/Cargo.toml --release --locked --bin skyfall-surface
Assert-Exit
New-Item -ItemType Directory -Force build/v2 | Out-Null
Copy-Item clients/target/release/skyfall-surface.exe build/v2/
Protect-Artifact "build/v2/skyfall-surface.exe"
$sha=(Get-FileHash build/v2/skyfall-surface.exe).Hash.ToLower()
Set-Content build/v2/skyfall_manifest.py "SHA256='$sha'" -Encoding ascii
python -m PyInstaller --noconfirm --windowed --noupx --collect-binaries vosk --hidden-import _cffi_backend --hidden-import win32timezone --copy-metadata google-genai --copy-metadata keyring --hidden-import keyring.backends.Windows --add-data "$PWD/$model;speech" --add-data "$PWD/src/skyfall/desktop/*.qss;skyfall/desktop" --add-data "$PWD/src/skyfall/desktop/*.svg;skyfall/desktop" --name Skyfall --paths src --paths build/v2 --specpath build/v2 --workpath build/v2/cache --distpath build/v2/output --add-binary "$PWD\build\v2\skyfall-surface.exe;." --add-data "$PWD\LICENSE;." src/skyfall/__main__.py
Assert-Exit
Protect-Artifact "build/v2/output/Skyfall/Skyfall.exe"
python scripts/package_msi.py
Assert-Exit
Protect-Artifact "dist/Skyfall-2.0.0-x64.msi"

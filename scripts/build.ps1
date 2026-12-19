param([string]$OutputRoot = ".", [switch]$UseExistingEnvironment)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (!(Test-Path .venv/Scripts/python.exe)) {
    uv venv --python 3.13
}
if (!$UseExistingEnvironment) {
    uv pip install -r requirements.txt
    if ($LASTEXITCODE) { throw 'Dependency installation failed' }
}
.venv/Scripts/python -m scripts.verify_probes
if ($LASTEXITCODE) { throw 'Invalid source validation samples' }
$dest = Join-Path $OutputRoot dist
$work = Join-Path $OutputRoot build
$spec = Join-Path $OutputRoot spec
if ($OutputRoot -eq ".") { $spec = "." }
$program = Join-Path $dest CapsWriterPro
$absolute = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath((Join-Path $program "CapsWriterPro.exe"))
if (Get-Process -Name CapsWriterPro -ErrorAction SilentlyContinue | Where-Object Path -eq $absolute) {
    throw 'Target client running. Use a separate -OutputRoot.'
}
.venv/Scripts/python -c "import comtypes.client as c; c.GetModule('UIAutomationCore.dll')"
if ($LASTEXITCODE) { throw 'UI Automation bindings failed' }
.venv/Scripts/python -m PyInstaller --distpath $dest --workpath $work --specpath $spec --noconfirm --windowed --onedir --name CapsWriterPro --hidden-import comtypes.gen.UIAutomationClient --collect-binaries onnxruntime --collect-all sherpa_onnx --collect-data opencc --collect-data pypinyin --collect-all rapidfuzz --exclude-module PySide6.QtNetwork --add-data "$(Resolve-Path LICENSE);." --add-data "$(Resolve-Path core/probes);core/probes" main.py
if ($LASTEXITCODE) { throw 'Packaging failed' }
Copy-Item LICENSE (Join-Path $program LICENSE)
.venv/Scripts/python -m scripts.verify_probes (Join-Path $program "_internal/core/probes")
if ($LASTEXITCODE) { throw 'Packaged validation samples invalid' }



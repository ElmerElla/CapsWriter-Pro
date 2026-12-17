$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (!(Test-Path .venv/Scripts/python.exe)) {
    uv venv --python 3.13
}
uv pip install -r requirements.txt
if ($LASTEXITCODE) { throw 'Dependency installation failed' }
.venv/Scripts/python -c "import comtypes.client as c; c.GetModule('UIAutomationCore.dll')"
if ($LASTEXITCODE) { throw 'UI Automation bindings failed' }
.venv/Scripts/python -m PyInstaller --noconfirm --windowed --onedir --name CapsWriterPro --hidden-import comtypes.gen.UIAutomationClient --collect-binaries onnxruntime --collect-data opencc --collect-data pypinyin --collect-all rapidfuzz --exclude-module PySide6.QtNetwork --add-data "LICENSE;." main.py
if ($LASTEXITCODE) { throw 'Packaging failed' }
Copy-Item LICENSE dist/CapsWriterPro/LICENSE



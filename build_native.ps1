$ErrorActionPreference = 'Stop'

$python = "d:/My Coding/PythonBlockyroids/.venv/Scripts/python.exe"

& $python -m pip install --upgrade pip
& $python -m pip install -r requirements.txt

& $python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name BlockyroidsNative `
  --add-data "webroot;webroot" `
  --add-data "RobotikaPixelGreek-nAWJR.otf;." `
  native/Blockyroids.py

Write-Host "Built: dist\\BlockyroidsNative.exe"

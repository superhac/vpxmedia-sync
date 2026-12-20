# Builds dist\vpxmedia-sync.exe in a throwaway virtualenv.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
py -3 -m venv .build-venv
.build-venv\Scripts\pip install -q -r requirements-build.txt
.build-venv\Scripts\python -m unittest discover -s tests
if ($LASTEXITCODE) { exit $LASTEXITCODE }
.build-venv\Scripts\pyinstaller --clean --noconfirm vpxmedia-sync.spec

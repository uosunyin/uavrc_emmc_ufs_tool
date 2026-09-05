$ErrorActionPreference = "Stop"

Write-Host "Building GL3224 x86 bridge..." -ForegroundColor Cyan

# This script MUST be run in a 32-bit Python environment.
# Recommended: install a dedicated 32-bit Python and create a venv with pyinstaller.

python -c "import sys; print('python_bits=', 64 if sys.maxsize > 2**32 else 32); assert sys.maxsize <= 2**32, 'Please use 32-bit Python to build x86 bridge.'"

python -m pip install --upgrade pip
python -m pip install pyinstaller

pyinstaller --noconfirm --clean --onefile --name gl3224_bridge_x86 tools\gl3224_bridge_x86.py

Write-Host "Done. Output: dist\gl3224_bridge_x86.exe" -ForegroundColor Green


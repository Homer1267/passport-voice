$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "[Passport Voice] 正在创建本地 Python 虚拟环境..."
    python -m venv .venv
}

& ".venv\Scripts\python.exe" -m pip install --upgrade pip
& ".venv\Scripts\pip.exe" install -r requirements.txt
& ".venv\Scripts\pip.exe" install -e . --no-deps

Write-Host "[Passport Voice] 正在启动本地 AI 麦克风桌面端..."
& ".venv\Scripts\python.exe" -m passport_voice @args

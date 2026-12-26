@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Passport Voice] 正在创建本地 Python 虚拟环境...
    python -m venv .venv || (
        echo 请先安装 Python 3.10+ 并勾选 "Add Python to PATH"
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
echo [Passport Voice] 正在检查并安装依赖...
python -m pip install --upgrade pip >nul
pip install -r requirements.txt
pip install -e . --no-deps >nul

echo [Passport Voice] 正在启动本地 AI 麦克风桌面端...
python -m passport_voice %*
pause

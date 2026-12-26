@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] 準備 Python 環境...
if not exist .venv\Scripts\python.exe (py -3 -m venv .venv || python -m venv .venv)
if not exist .venv\Scripts\python.exe (
  echo 找不到 Python，請先到 https://www.python.org/downloads/ 安裝。
  pause
  exit /b 1
)
echo [2/3] 安裝套件，第一次要下載幾百 MB，請等一下...
.venv\Scripts\python -m pip install --disable-pip-version-check -U -r requirements.txt
if errorlevel 1 (
  echo 套件安裝失敗，請把上面的紅字傳給 Claude。
  pause
  exit /b 1
)
echo [3/3] 啟動遊戲，第一次會再下載約 360MB 的模型...
.venv\Scripts\python -u -m dubgame --share
pause

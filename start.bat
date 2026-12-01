@echo off
setlocal
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
set "URL=http://127.0.0.1:8787"

rem ---------- 0. 已经在跑就直接打开页面 ----------
if not exist "%PY%" goto :bootstrap
"%PY%" -c "import urllib.request;urllib.request.urlopen('%URL%/api/health',timeout=2)" >nul 2>nul
if not errorlevel 1 goto :already

rem ---------- 1. 首次运行: 准备环境 ----------
:bootstrap
if not exist "%PY%" goto :makevenv
echo [1/3] 环境已就绪
goto :run

:makevenv
echo [1/3] 首次运行: 创建虚拟环境, 约 10 秒...
where py >nul 2>nul
if errorlevel 1 goto :plainvenv
py -3.12 -m venv .venv 2>nul
if not exist "%PY%" py -3 -m venv .venv
goto :checkvenv

:plainvenv
python -m venv .venv

:checkvenv
if not exist "%PY%" goto :err_python
echo [2/3] 安装依赖, 第一次要几十秒...
"%PY%" -m pip install --no-cache-dir -r requirements.txt
if errorlevel 1 goto :err_pip
"%PY%" -c "import fastapi, yaml, bs4" >nul 2>nul
if errorlevel 1 goto :err_pip

rem ---------- 2. 起服务 ----------
:run
echo [3/3] 启动服务...
echo.
echo   ==========================================================
echo    竞品监控: %URL%
echo.
echo    关闭这个黑窗口, 服务就停了.
echo    数据都在 data\monitor.db - 拷走这一个文件 = 全部历史
echo   ==========================================================
echo.
if not defined PM_NO_BROWSER start "" /b "%PY%" -c "import time,webbrowser;time.sleep(2.5);webbrowser.open('%URL%')"
"%PY%" -m app.server
goto :eof

:already
echo.
echo   服务已经在运行: %URL%
if not defined PM_NO_BROWSER start "" %URL%
ping -n 4 127.0.0.1 >nul
goto :eof

:err_python
echo.
echo  [失败] 没建出虚拟环境.
echo  需要 Python 3.11 或 3.12. 命令行先试: py -3.12 -V
echo  没有 py 的话, 去 python.org 装 3.12 并勾选 Add to PATH.
echo.
pause
goto :eof

:err_pip
echo.
echo  [失败] 依赖没装成功, 多半是网络问题.
echo  如果用的是 IDE 自带 python, 它的 site-packages 可能被污染
echo  症状: python -c "import yaml" 报 PermissionError
echo  处理: 删掉本目录的 .venv, 改用系统 python 3.12 再跑本脚本
echo.
pause
goto :eof

@echo off
setlocal
cd /d "%~dp0"

echo 正在打开浏览器的扩展管理页...
where msedge >nul 2>nul
if not errorlevel 1 (
  start "" msedge "edge://extensions/"
  goto :show
)
where chrome >nul 2>nul
if not errorlevel 1 (
  start "" chrome "chrome://extensions/"
  goto :show
)
echo 没找到 Edge 或 Chrome, 请手动打开扩展管理页.
pause
goto :eof

:show
echo.
echo   在扩展页里:
echo     1. 打开右上角 "开发人员模式"
echo     2. 点 "加载解压缩的扩展"
echo     3. 选择文件夹: %CD%\extension
echo.
echo   装好后把图标固定到工具栏, 点开就能开始抓取.
echo.
explorer "%CD%\extension"
ping -n 9 127.0.0.1 >nul

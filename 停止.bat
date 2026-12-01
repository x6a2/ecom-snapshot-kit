@echo off
setlocal
cd /d "%~dp0"

set "PID="
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8787" ^| findstr "LISTENING"') do set "PID=%%p"

if not defined PID goto :notrunning

echo 正在停止服务, 进程号 %PID% ...
taskkill /F /PID %PID% >nul 2>nul
if errorlevel 1 goto :failed

echo 已停止.
echo.
echo   数据不受影响, 全在 data\monitor.db
echo   下次双击 start.bat 就恢复.
ping -n 4 127.0.0.1 >nul
goto :eof

:failed
echo 停止失败, 可能权限不够. 打开任务管理器, 结束 python.exe 进程即可.
pause
goto :eof

:notrunning
echo 服务没有在运行, 不用停.
ping -n 3 127.0.0.1 >nul

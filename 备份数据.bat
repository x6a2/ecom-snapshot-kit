@echo off
setlocal
cd /d "%~dp0"

set "STAMP=%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%-%TIME:~0,2%%TIME:~3,2%"
set "STAMP=%STAMP: =0%"

if not exist "data\monitor.db" (
  echo 还没有数据: data\monitor.db 不存在.
  pause
  goto :eof
)

if not exist "data\backup" mkdir "data\backup"
copy /y "data\monitor.db" "data\backup\monitor-%STAMP%.db" >nul
if errorlevel 1 (
  echo 备份失败, 数据库可能正被服务占用. 先关掉服务窗口再试.
  echo 提示: 用 sqlite3 的热备份也行, 但本工具不依赖它.
  pause
  goto :eof
)

echo 已备份: data\backup\monitor-%STAMP%.db
echo.
echo 换电脑: 把 data\monitor.db 拷到新机器同一位置即可.
ping -n 5 127.0.0.1 >nul

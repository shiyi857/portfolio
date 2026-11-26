@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>&1
if %errorlevel%==0 set PY=py -3
if not defined PY (
  where python >nul 2>&1
  if %errorlevel%==0 set PY=python
)
if not defined PY (
  if exist "C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set PY="C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
)
if not defined PY (
  echo.
  echo 没找到 Python。请先安装 Python 3 并勾选 Add python.exe to PATH。
  echo 下载：https://www.python.org/downloads/windows/
  echo.
  pause
  exit /b 1
)
%PY% "tools\admin.py" 9000
pause

@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

if "%~1"=="" goto usage

set "PYEXE="

rem 1) local virtualenv (developer setup)
if exist ".venv\Scripts\python.exe" goto run_venv

rem 2) official Python launcher on Windows
where py >nul 2>nul
if errorlevel 1 goto try_dsh
py -3 -c "import sys" >nul 2>nul
if errorlevel 1 goto try_dsh
py -3 reelboard.py %*
goto finish

:try_dsh
rem 3) Python bundled with DeepSeek Harness
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" (
  set "PYEXE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
  goto run_pyexe
)

rem 4) common per-user and machine-wide installs
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%~fD\python.exe" set "PYEXE=%%~fD\python.exe"
)
if defined PYEXE goto run_pyexe
for /d %%D in ("C:\Python3*") do (
  if exist "%%~fD\python.exe" set "PYEXE=%%~fD\python.exe"
)
if defined PYEXE goto run_pyexe

rem 5) python on PATH (the version check skips the Microsoft Store alias)
where python >nul 2>nul
if errorlevel 1 goto no_python
python -c "import sys" >nul 2>nul
if errorlevel 1 goto no_python
python reelboard.py %*
goto finish

:no_python
echo 未找到可用的 Python 3.10+。
echo 请安装 Python 3.10 或更新版本（安装时勾选 "Add python.exe to PATH"）：
echo   https://www.python.org/downloads/windows/
goto finish

:usage
echo ReelBoard 用法：
echo   reelboard.cmd run "素材目录"
echo   reelboard.cmd serve
echo   reelboard.cmd scan "素材目录"
echo.
echo 例如：
echo   reelboard.cmd run "D:\素材\2026"
echo.
echo 也可以在终端里用 python reelboard.py，参数相同。
goto finish

:run_venv
".venv\Scripts\python.exe" reelboard.py %*
goto finish

:run_pyexe
"%PYEXE%" reelboard.py %*
goto finish

:finish
set "CODE=%errorlevel%"
if not "%CODE%"=="0" (
  echo.
  echo 命令结束，退出码 %CODE%。
  pause
)
exit /b %CODE%

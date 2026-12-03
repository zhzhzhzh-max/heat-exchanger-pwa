@echo off
chcp 65001 >nul
setlocal EnableExtensions
title 换热器计算设计工具 · PWA
set "PY=C:\Users\Administrator\Desktop\python312\python.exe"
if not exist "%PY%" set "PY=python"
set "PORT=8100"
if not "%~1"=="" set "PORT=%~1"
cd /d "%~dp0"
echo 正在启动本地静态服务，端口 %PORT% ...
start "" "http://127.0.0.1:%PORT%/index.html"
"%PY%" "%~dp0serve.py" %PORT%
pause

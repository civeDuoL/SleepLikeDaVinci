@echo off
setlocal
set "PY=D:\conda_envs\common_env\pythonw.exe"
if not exist "%PY%" set "PY=pythonw.exe"
start "" "%PY%" -B "%~dp0desktop.py"

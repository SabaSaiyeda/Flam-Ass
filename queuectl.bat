@echo off
REM queuectl.bat - Windows batch wrapper for queuectl
REM This allows running queuectl commands without needing Python in PATH

"C:/Program Files/Python312/python.exe" "%~dp0queuectl.py" %*
@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0trafficlight.ps1" %*

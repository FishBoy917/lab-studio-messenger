@echo off
timeout /t 3 /nobreak >nul
schtasks /End /TN "LabStudio_P1_MessengerWorker"
timeout /t 2 /nobreak >nul
schtasks /Run /TN "LabStudio_P1_MessengerWorker"

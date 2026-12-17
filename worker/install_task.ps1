# P1 사내 메신저 워커 — Windows 작업 스케줄러 등록 (로그온 시 자동 시작, 창 없이 실행)
#   사용: powershell -ExecutionPolicy Bypass -File install_task.ps1
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py  = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command python.exe).Source }
$script = Join-Path $dir 'messenger_worker.py'

if (-not (Test-Path (Join-Path $dir '.env'))) {
  Write-Host '.env 가 없습니다. .env.example 을 복사해 키를 채운 뒤 다시 실행하세요.' -ForegroundColor Yellow
  exit 1
}

$action  = New-ScheduledTaskAction -Execute $py -Argument "`"$script`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn
$set     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
             -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
             -ExecutionTimeLimit (New-TimeSpan -Days 0)
Register-ScheduledTask -TaskName 'LabStudio_P1_MessengerWorker' -Action $action -Trigger $trigger `
  -Settings $set -Description '사내 메신저 담당 직원 자동 답장 워커 (P1)' -Force | Out-Null
Start-ScheduledTask -TaskName 'LabStudio_P1_MessengerWorker'
Start-Sleep -Seconds 3
Get-ScheduledTask -TaskName 'LabStudio_P1_MessengerWorker' | Select-Object TaskName, State
Get-Process pythonw -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, StartTime
Write-Host '등록 완료. 로그: worker\worker.log'


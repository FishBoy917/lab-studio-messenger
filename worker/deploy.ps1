# Lab Studio - one-time deploy prepare (miniPC, PowerShell)
#   Run once from the repo root:
#     cd D:\LabStudio\projects\lab-studio-messenger; git pull; .\worker\deploy.ps1
# Afterwards the worker itself pulls new code from Supabase public.lab_deploy every 15s,
# so no more long commands have to be typed on the remote screen.
# This file is ASCII only on purpose (PowerShell 5.1 reads non-BOM files as ANSI).
$ErrorActionPreference = 'Continue'

$dir  = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $dir
Set-Location $repo
Write-Host "[deploy] repo = $repo"

$envPath = Join-Path $dir '.env'
if (-not (Test-Path -LiteralPath $envPath)) {
  Write-Host '[deploy] worker\.env is missing (see worker\.env.example)' -ForegroundColor Yellow
  exit 1
}

# 1) .env patch - only these keys change, secrets stay untouched
$want = [ordered]@{ 'WORKER_INTERVAL' = '2'; 'DEPLOY_SYNC_INTERVAL' = '15'; 'ROGI_INTERVAL' = '30' }
$out = New-Object System.Collections.Generic.List[string]
$seen = @{}
foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
  if ($line -match '^\s*([A-Za-z0-9_]+)\s*=') {
    $k = $matches[1]
    if ($want.Contains($k)) { $out.Add("$k=$($want[$k])"); $seen[$k] = $true; continue }
  }
  $out.Add($line)
}
foreach ($k in $want.Keys) { if (-not $seen.ContainsKey($k)) { $out.Add("$k=$($want[$k])") } }
Copy-Item -LiteralPath $envPath -Destination "$envPath.bak-$(Get-Date -Format yyyyMMdd-HHmmss)" -Force
Set-Content -LiteralPath $envPath -Value $out -Encoding UTF8
Write-Host '[deploy] .env patched: WORKER_INTERVAL=2 DEPLOY_SYNC_INTERVAL=15 ROGI_INTERVAL=30'

# 2) python check + syntax check of the worker files
$py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source }
if (-not $py) { Write-Host '[deploy] python not found' -ForegroundColor Yellow; exit 1 }
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = $py }
Write-Host "[deploy] python = $py"
& $py -m py_compile (Join-Path $dir 'messenger_worker.py')
if ($LASTEXITCODE -ne 0) { Write-Host '[deploy] messenger_worker.py compile FAILED' -ForegroundColor Red; exit 1 }
& $py -m py_compile (Join-Path $dir 'rogi_runner.py')
if ($LASTEXITCODE -ne 0) { Write-Host '[deploy] rogi_runner.py compile FAILED' -ForegroundColor Red; exit 1 }
Write-Host '[deploy] py_compile ok'

# 3) restart helper task (worker restarts itself through this after an auto deploy)
$helper = Join-Path $dir 'restart_helper.py'
$act = New-ScheduledTaskAction -Execute $pyw -Argument "`"$helper`"" -WorkingDirectory $dir
$trg = New-ScheduledTaskTrigger -AtLogOn
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
         -MultipleInstances Parallel -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName 'LabStudio_P1_WorkerRestart' -Action $act -Trigger $trg `
  -Settings $set -Description 'worker restart helper (auto deploy)' -Force | Out-Null
Write-Host '[deploy] restart helper task registered: LabStudio_P1_WorkerRestart'

# 4) restart the messenger worker
& schtasks /End /TN LabStudio_P1_MessengerWorker 2>$null | Out-Null
Start-Sleep -Seconds 2
& schtasks /Run /TN LabStudio_P1_MessengerWorker | Out-Null
Start-Sleep -Seconds 5
Get-ScheduledTask -TaskName 'LabStudio_P1_MessengerWorker' | Select-Object TaskName, State | Format-Table -AutoSize

# 5) compare local files with Supabase public.lab_deploy (sha256)
& $py (Join-Path $dir 'messenger_worker.py') --deploy-check
Write-Host '[deploy] done. log: worker\worker.log / worker\rogi.log'

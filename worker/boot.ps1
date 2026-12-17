# Lab Studio - worker bootstrap (miniPC, one time)
# Reads Supabase public.lab_deploy with the local worker\.env token, writes the worker files,
# verifies them, patches .env, registers the restart helper task and restarts the worker.
# ASCII only (PowerShell 5.1 reads non-BOM files as ANSI).
$ErrorActionPreference = 'Continue'
$repo = 'D:\LabStudio\projects\lab-studio-messenger'
if (-not (Test-Path -LiteralPath $repo)) { Write-Host "[boot] repo not found: $repo" -ForegroundColor Red; exit 1 }
$workerDir = Join-Path $repo 'worker'
$envPath = Join-Path $workerDir '.env'
if (-not (Test-Path -LiteralPath $envPath)) { Write-Host "[boot] .env not found: $envPath" -ForegroundColor Red; exit 1 }

# 1) token + project ref from .env
$cfg = @{}
foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
  if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') { $cfg[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'") }
}
$token = $cfg['SUPABASE_PAT']
$ref = $cfg['LAB_REF']
if (-not $token) { Write-Host '[boot] SUPABASE_PAT missing in worker\.env' -ForegroundColor Red; exit 1 }
if (-not $ref) { $ref = 'odqxvjmllpmpbqgrdeyv' }
$api = "https://api.supabase.com/v1/projects/$ref/database/query"
Write-Host "[boot] repo=$repo ref=$ref"

function Invoke-Sql([string]$sql) {
  $body = @{ query = $sql } | ConvertTo-Json -Compress
  return Invoke-RestMethod -Method Post -Uri $api -Headers @{ Authorization = "Bearer $token" } `
           -ContentType 'application/json' -Body $body -TimeoutSec 90
}

# 2) list deploy targets
$targets = Invoke-Sql "select target_path, sha256, restart_needed from public.lab_deploy order by target_path"
if (-not $targets) { Write-Host '[boot] lab_deploy is empty' -ForegroundColor Yellow; exit 1 }
Write-Host ("[boot] deploy targets: " + (($targets | ForEach-Object { $_.target_path }) -join ', '))

$changed = @()
foreach ($row in $targets) {
  $rel = $row.target_path
  if ($rel -eq '.env') { continue }
  $path = Join-Path $repo ($rel -replace '/', '\')
  $want = $row.sha256
  if ((Test-Path -LiteralPath $path)) {
    $have = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
    if ($have -eq $want) { Write-Host "[boot] same  $rel"; continue }
  }
  $res = Invoke-Sql ("select content_b64 from public.lab_deploy where target_path = '" + $rel + "'")
  $b64 = $res[0].content_b64
  $bytes = [Convert]::FromBase64String($b64)
  $sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-', '').ToLower()
  if ($sha -ne $want) { Write-Host "[boot] hash mismatch $rel (want $want got $sha)" -ForegroundColor Red; continue }
  if (Test-Path -LiteralPath $path) {
    Copy-Item -LiteralPath $path -Destination ("$path.bak-" + (Get-Date -Format yyyyMMdd-HHmmss)) -Force
  } else {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $path) | Out-Null
  }
  [IO.File]::WriteAllBytes($path, $bytes)
  Write-Host "[boot] wrote $rel ($($bytes.Length) bytes)"
  $changed += $rel
}

# 3) syntax check
$py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source }
if (-not $py) { Write-Host '[boot] python not found' -ForegroundColor Red; exit 1 }
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = $py }
foreach ($f in @('messenger_worker.py', 'rogi_runner.py')) {
  $p = Join-Path $workerDir $f
  if (Test-Path -LiteralPath $p) {
    & $py -m py_compile $p
    if ($LASTEXITCODE -ne 0) { Write-Host "[boot] compile FAILED: $f (backups are next to the file)" -ForegroundColor Red; exit 1 }
    Write-Host "[boot] compile ok: $f"
  }
}

# 4) .env patch (only these keys)
$wantEnv = [ordered]@{ 'WORKER_INTERVAL' = '2'; 'DEPLOY_SYNC_INTERVAL' = '15'; 'ROGI_INTERVAL' = '30' }
$out = New-Object System.Collections.Generic.List[string]
$seen = @{}
foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
  if ($line -match '^\s*([A-Za-z0-9_]+)\s*=') {
    $k = $matches[1]
    if ($wantEnv.Contains($k)) { $out.Add("$k=$($wantEnv[$k])"); $seen[$k] = $true; continue }
  }
  $out.Add($line)
}
foreach ($k in $wantEnv.Keys) { if (-not $seen.ContainsKey($k)) { $out.Add("$k=$($wantEnv[$k])") } }
Copy-Item -LiteralPath $envPath -Destination ("$envPath.bak-" + (Get-Date -Format yyyyMMdd-HHmmss)) -Force
Set-Content -LiteralPath $envPath -Value $out -Encoding UTF8
Write-Host '[boot] .env patched: WORKER_INTERVAL=2 DEPLOY_SYNC_INTERVAL=15 ROGI_INTERVAL=30'

# 5) restart helper task
$helper = Join-Path $workerDir 'restart_helper.py'
if (Test-Path -LiteralPath $helper) {
  $act = New-ScheduledTaskAction -Execute $pyw -Argument "`"$helper`"" -WorkingDirectory $workerDir
  $trg = New-ScheduledTaskTrigger -AtLogOn
  $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
           -MultipleInstances Parallel -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
  Register-ScheduledTask -TaskName 'LabStudio_P1_WorkerRestart' -Action $act -Trigger $trg `
    -Settings $set -Description 'worker restart helper (auto deploy)' -Force | Out-Null
  Write-Host '[boot] restart helper task registered'
}

# 6) git commit + push (miniPC credentials)
if (Test-Path -LiteralPath (Join-Path $repo '.git')) {
  Push-Location $repo
  $paths = $changed | ForEach-Object { $_.Replace('/', '\') }
  & git add -- $paths
  & git -c user.name='Lab Studio' -c user.email='fishboy917@gmail.com' commit -m 'deploy: final integrated worker (lab_deploy bootstrap)' 2>&1 | Select-Object -First 4
  & git push origin HEAD:main 2>&1 | Select-Object -First 4
  Pop-Location
}

# 7) restart worker
& schtasks /End /TN LabStudio_P1_MessengerWorker 2>$null | Out-Null
Start-Sleep -Seconds 2
& schtasks /Run /TN LabStudio_P1_MessengerWorker | Out-Null
Start-Sleep -Seconds 6
Get-ScheduledTask -TaskName 'LabStudio_P1_MessengerWorker' | Select-Object TaskName, State | Format-Table -AutoSize
Get-Process pythonw -ErrorAction SilentlyContinue | Select-Object Id, StartTime | Format-Table -AutoSize

# 8) verify against lab_deploy
& $py (Join-Path $workerDir 'messenger_worker.py') --deploy-check
Write-Host '[boot] done'

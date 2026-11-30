# Windows Task Scheduler for Job Hunter Lite (phase 5). Run in PowerShell from the repo folder:
#   powershell -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Install     # create the tasks
#   powershell -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Remove      # delete them
#   powershell -ExecutionPolicy Bypass -File scripts\schedule.ps1              # show what would be created
# Tasks run as the current user, only when logged on, and never with elevated rights.
#   JobScout Daily 07:00 / 13:00  -> python -m jobscout daily   (scan, prepare, Telegram cards + report)
#   JobScout Bot (at log on)      -> python -m jobscout bot     (listens for the Telegram buttons)
#   JobScout Daily catch-up (at log on) -> daily --if-stale 6    (runs only if the last run is older than 6 h)
param([switch]$Install, [switch]$Remove)

$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repo ".venv\Scripts\python.exe"
$tasks = @(
  @{ Name = "JobScout Daily 07-00"; Args = "daily"; Trigger = (New-ScheduledTaskTrigger -Daily -At "07:00") },
  @{ Name = "JobScout Daily 13-00"; Args = "daily"; Trigger = (New-ScheduledTaskTrigger -Daily -At "13:00") },
  @{ Name = "JobScout Bot";         Args = "bot";   Trigger = (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) },
  # catch-up: a laptop that slept through 07:00/13:00 runs once at log-on, unless a run succeeded in the last 6 h
  @{ Name = "JobScout Daily catch-up"; Args = "daily --if-stale 6"; Trigger = (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) }
)

foreach ($t in $tasks) {
  if ($Remove) {
    Unregister-ScheduledTask -TaskName $t.Name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "removed: $($t.Name)"
    continue
  }
  # one log per task: the bot keeps its log open, and a shared file made every other task fail (found 2026-11-30)
  $log = Join-Path $repo ("out\scheduler-" + ($t.Name -replace '^JobScout ', '' -replace '[^A-Za-z0-9]+', '-').ToLower() + ".log")
  $cmd = "/c set PYTHONIOENCODING=utf-8 && `"$py`" -m jobscout $($t.Args) >> `"$log`" 2>&1"
  if (-not $Install) { Write-Output "would create: $($t.Name) -> cmd.exe $cmd"; continue }
  $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory $repo
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
              -ExecutionTimeLimit (New-TimeSpan -Hours 2)
  if ($t.Args -eq "bot") { $settings.ExecutionTimeLimit = "PT0S" }   # the bot keeps running
  $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $t.Trigger -Settings $settings `
                         -Principal $principal -Force | Out-Null
  Write-Output "created: $($t.Name)"
}

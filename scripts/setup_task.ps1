# Registers a Windows Task Scheduler job that runs the agent every day at 08:30.
# Run:   powershell -ExecutionPolicy Bypass -File scripts\setup_task.ps1  [-Time 08:30] [-TaskName JobAgentDaily]
param(
    [string]$Time = "08:30",
    [string]$TaskName = "JobAgentDaily"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Bat = Join-Path $Root "scripts\run_daily.bat"

$action   = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$Bat`"" -WorkingDirectory $Root
$trigger  = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable: if the PC was off/asleep at 08:30, run as soon as it is back.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
# Runs as you, only while you are signed in (no password stored).
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Daily AI job-hunting agent (job-agent)" | Out-Null

Write-Host "Scheduled '$TaskName' daily at $Time -> $Bat"
Write-Host "Test it now:   Start-ScheduledTask -TaskName $TaskName ; then check logs\scheduler.log"
Write-Host "Remove it:     powershell -ExecutionPolicy Bypass -File scripts\remove_task.ps1"

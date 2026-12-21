param([string]$TaskName = "JobAgentDaily")
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "Removed $TaskName"

# JARVIS autostart: per-user logon task, no admin required.
# Run from the JARVIS folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# The Python CLI generates the same task with exact paths:
#   python -m friday.daemon install-autostart --root .
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$daemonExe = Join-Path $root 'jarvis-daemon.exe'
if (Test-Path $daemonExe) {
    $command = $daemonExe
    $arguments = 'run'
} else {
    $pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
    if (-not $pythonw) {
        $python = (Get-Command python.exe -ErrorAction Stop).Source
        $candidate = Join-Path (Split-Path $python) 'pythonw.exe'
        $pythonw = if (Test-Path $candidate) { $candidate } else { $python }
    }
    $command = $pythonw
    $arguments = '-m friday.daemon run'
}
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>JARVIS personal assistant daemon</Description><URI>\JARVIS Daemon</URI></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><Delay>PT15S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled><Hidden>false</Hidden>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>7</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>$command</Command>
    <Arguments>$arguments</Arguments>
    <WorkingDirectory>$root</WorkingDirectory>
  </Exec></Actions>
</Task>
"@
$path = Join-Path $env:TEMP 'jarvis-daemon-task.xml'
[IO.File]::WriteAllText($path, $xml, [Text.Encoding]::Unicode)
schtasks /Create /TN 'JARVIS Daemon' /XML $path /F
schtasks /Query /TN 'JARVIS Daemon' /FO LIST
Write-Host 'JARVIS will start at logon. Remove with scripts\uninstall_autostart.ps1'

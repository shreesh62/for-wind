# JARVIS autostart: per-user logon task, no admin required.
# Run from the JARVIS folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# The Python CLI generates the same task with exact paths:
#   python -m friday.daemon install-autostart --root .
$ErrorActionPreference = 'Stop'
if ($env:FRIDAY_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$' -or $env:JARVIS_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$') {
    Write-Host '[abort] FRIDAY_DRY_RUN=1: live script will not override the safety setting'
    exit 2
}
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
# Source layout: jarvis-daemon.exe beside the root. Installer
# layout: jarvis-daemon\jarvis-daemon.exe under the install dir.
$daemonExe = Join-Path $root 'jarvis-daemon.exe'
if (-not (Test-Path $daemonExe -PathType Leaf)) {
    $nested = Join-Path $root 'jarvis-daemon\jarvis-daemon.exe'
    if (Test-Path $nested -PathType Leaf) { $daemonExe = $nested }
}
if (Test-Path $daemonExe -PathType Leaf) {
    $command = $daemonExe
    $arguments = 'run'
} else {
    # Project venv only (crazy276): whatever pythonw PATH
    # happens to resolve to is a different interpreter than
    # the reviewed one (and a PATH shim is code execution at
    # every logon). No venv = run setup first, honestly.
    $venvPythonw = Join-Path $root '.venv312\Scripts\pythonw.exe'
    if (-not (Test-Path $venvPythonw -PathType Leaf)) {
        throw "No jarvis-daemon.exe and no project venv pythonw at $venvPythonw; run scripts\setup_dev_env.ps1 first. Refusing a PATH interpreter for a logon task."
    }
    $pythonw = $venvPythonw
    $command = $pythonw
    $arguments = '-m friday.daemon run'
}
# Paths may contain &, <, > or quotes (e.g. C:\Users\A&B\...):
# every interpolated value is XML-escaped, never raw.
function ConvertTo-XmlText([string]$value) {
    return [Security.SecurityElement]::Escape($value)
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
    <Command>$(ConvertTo-XmlText $command)</Command>
    <Arguments>$(ConvertTo-XmlText $arguments)</Arguments>
    <WorkingDirectory>$(ConvertTo-XmlText $root)</WorkingDirectory>
  </Exec></Actions>
</Task>
"@
$path = Join-Path $env:TEMP ("jarvis-daemon-task-" +
    [Guid]::NewGuid().ToString('N') + '.xml')
try {
    [IO.File]::WriteAllText($path, $xml, [Text.Encoding]::Unicode)
    # Quoted: TEMP under a spaced username must stay one argument.
    schtasks /Create /TN 'JARVIS Daemon' /XML `"$path`" /F
    if ($LASTEXITCODE -ne 0) {
        throw "schtasks /Create failed with exit code $LASTEXITCODE"
    }
    $registered = schtasks /Query /TN 'JARVIS Daemon' /XML
    if ($LASTEXITCODE -ne 0) {
        throw "schtasks /Query failed with exit code $LASTEXITCODE; task not verified"
    }
    # Element-bound verification (crazy293): the Exec
    # Command/Arguments the scheduler registered must be
    # exactly the ones this script meant to install, not
    # the command string appearing anywhere in the XML.
    [xml]$registeredDoc = "$registered"
    $registeredCommand = [string]$registeredDoc.Task.Actions.Exec.Command
    $registeredArguments = [string]$registeredDoc.Task.Actions.Exec.Arguments
    if ($registeredCommand -ne $command -or $registeredArguments -ne $arguments) {
        throw "registered task command does not match $command; not verified"
    }
} finally {
    Remove-Item $path -Force -ErrorAction SilentlyContinue
}
Write-Host 'JARVIS will start at logon. Remove with scripts\uninstall_autostart.ps1'

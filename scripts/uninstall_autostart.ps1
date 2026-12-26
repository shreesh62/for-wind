# Remove JARVIS autostart task (does not delete profile data).
# A query failure is only "not present" when schtasks says so;
# access-denied/schtasks-missing must not report success. The
# delete is verified by querying again afterwards.
$ErrorActionPreference = 'Stop'
if ($env:FRIDAY_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$' -or $env:JARVIS_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$') {
    Write-Host '[abort] FRIDAY_DRY_RUN=1: live script will not override the safety setting'
    exit 2
}
$queryOut = schtasks /Query /TN 'JARVIS Daemon' /FO LIST 2>&1
if ($LASTEXITCODE -ne 0) {
    if ("$queryOut" -match 'cannot find|does not exist|not found') {
        Write-Host 'JARVIS autostart task is not present; nothing to remove.'
        exit 0
    }
    throw "schtasks /Query failed with exit code $LASTEXITCODE`: $queryOut"
}
# Identity before delete (crazy276): a same-named task of the
# user's is not ours to remove. The registered action must
# run our daemon exe or python -m friday.daemon.
$taskXml = schtasks /Query /TN 'JARVIS Daemon' /XML 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "schtasks /Query /XML failed with exit code $LASTEXITCODE`: $taskXml"
}
# Element-bound identity (crazy293): the daemon name in a
# description/comment is not proof; the Exec Command (and
# Arguments for the python form) must name our daemon.
[xml]$taskDoc = "$taskXml"
$taskCommand = [string]$taskDoc.Task.Actions.Exec.Command
$taskArguments = [string]$taskDoc.Task.Actions.Exec.Arguments
$isDaemonExe = $taskCommand -like '*\jarvis-daemon.exe'
$isDaemonModule = ($taskCommand -match '(?i)(py|python\d*(\.\d+)?|pythonw\d*(\.\d+)?)(\.exe)?$') -and ($taskArguments -match '^\s*-m\s+friday\.daemon(\s|$)')
if (-not ($isDaemonExe -or $isDaemonModule)) {
    throw 'A task named JARVIS Daemon exists but does not run jarvis-daemon.exe or friday.daemon; refusing to delete another program''s task.'
}
schtasks /Delete /TN 'JARVIS Daemon' /F
if ($LASTEXITCODE -ne 0) {
    throw "schtasks /Delete failed with exit code $LASTEXITCODE"
}
$verifyOut = schtasks /Query /TN 'JARVIS Daemon' /FO LIST 2>&1
if ($LASTEXITCODE -eq 0) {
    throw 'JARVIS autostart task still present after delete'
}
if ("$verifyOut" -notmatch 'cannot find|does not exist|not found') {
    # Any other query failure (access denied, schtasks broken)
    # does not prove the task is gone.
    throw "schtasks /Query verify failed with exit code $LASTEXITCODE`: $verifyOut"
}
Write-Host 'JARVIS autostart removed.'

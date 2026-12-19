# Remove JARVIS autostart task (does not delete profile data).
schtasks /Delete /TN 'JARVIS Daemon' /F
Write-Host 'JARVIS autostart removed.'

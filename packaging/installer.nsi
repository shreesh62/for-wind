; JARVIS per-user NSIS installer. This is the ONE canonical
; installer: it bundles the Tauri shell AND the PyInstaller
; daemon sidecar. The Tauri bundle is disabled
; (shell/src-tauri/tauri.conf.json bundle.active=false) because
; a shell-only Tauri NSIS package would install an app with no
; daemon; re-enable it only when it bundles the sidecar and
; uninstall hooks, and then retire this script instead of
; shipping two installers.
; No admin, no service: installs under %LOCALAPPDATA%\Programs\Jarvis,
; profile data lives in %APPDATA%\Jarvis and is KEPT on uninstall
; unless the user explicitly deletes it. Daemon autostart is a
; Task Scheduler logon task in the interactive session (created by
; first-run onboarding), never a Windows service; uninstall
; removes that JARVIS-owned task and the Start Menu shortcut,
; and nothing else outside the install directory.
; Unsigned builds trigger SmartScreen: document
; More info -> Run anyway for early builds; never disable
; SmartScreen globally.
; Build (Windows): makensis packaging\installer.nsi
; Inputs expected beside this script at build time:
;   ..\shell\src-tauri\target\release\Jarvis.exe   (Tauri shell)
;   ..\dist\jarvis-daemon\                          (PyInstaller sidecar)

Unicode True
RequestExecutionLevel user
; Single version source for this script; must match
; shell/src-tauri/tauri.conf.json + Cargo.toml (build dry-run
; checks the drift, an updater manifest must agree too).
!define JARVIS_VERSION "0.1.0"
Name "JARVIS"
VIProductVersion "0.1.0.0"
VIAddVersionKey "ProductName" "JARVIS"
VIAddVersionKey "FileDescription" "JARVIS desktop assistant installer"
VIAddVersionKey "FileVersion" "${JARVIS_VERSION}"
VIAddVersionKey "ProductVersion" "${JARVIS_VERSION}"
VIAddVersionKey "CompanyName" "JARVIS"
VIAddVersionKey "LegalCopyright" "Apache-2.0 (see LICENSE)"
VIAddVersionKey "OriginalFilename" "Jarvis-Setup.exe"
; Explicit: repo root, where docs/hash steps look for it.
OutFile "..\Jarvis-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Jarvis"
InstallDirRegKey HKCU "Software\Jarvis" "InstallDir"
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "WordFunc.nsh"
!include "FileFunc.nsh"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
; The shipped licence is shown before install, not just
; dropped into the install folder afterwards.
!insertmacro MUI_PAGE_LICENSE "..\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ; Per-user paths ($LOCALAPPDATA/$APPDATA/$SMPROGRAMS) must be
  ; the current user's, never the all-users profile.
  SetShellVarContext current
FunctionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

; Installing/uninstalling over a running shell or daemon
; half-overwrites locked exes and leaves a mixed-version
; install that still reports success. Refuse until closed;
; never kill the user's running assistant from an installer.
!macro CheckNotRunning un
Function ${un}CheckNotRunning
  nsExec::ExecToStack 'cmd /C tasklist /FI "IMAGENAME eq Jarvis.exe" /NH | find /I "Jarvis.exe" >NUL'
  Pop $0
  Pop $1
  IntCmp $0 0 running
  nsExec::ExecToStack 'cmd /C tasklist /FI "IMAGENAME eq jarvis-daemon.exe" /NH | find /I "jarvis-daemon.exe" >NUL'
  Pop $0
  Pop $1
  IntCmp $0 0 running
  Goto not_running
  running:
    Abort "JARVIS is running. Close JARVIS (orb/panel and daemon) and run this again; nothing was changed."
  not_running:
FunctionEnd
!macroend
!insertmacro CheckNotRunning ""
!insertmacro CheckNotRunning "un."

; The Tauri shell needs the Microsoft Edge WebView2 runtime.
; Without it the installed app opens nothing, so check the
; Evergreen runtime registration and say exactly what to
; install instead of shipping a dead shortcut. (No silent
; download: installers do not fetch code unasked.)
Function CheckWebView2
  ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-11D5-8B3B-00C04F79EF7C}" "pv"
  StrCmp $0 "0.0.0.0" webview2_hkcu
  StrCmp $0 "" webview2_hkcu webview2_ok
  webview2_hkcu:
  ReadRegStr $0 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-11D5-8B3B-00C04F79EF7C}" "pv"
  StrCmp $0 "" webview2_missing
  StrCmp $0 "0.0.0.0" webview2_missing
  Goto webview2_ok
  webview2_missing:
    Abort "Microsoft Edge WebView2 Runtime is not installed; JARVIS needs it. Install it from https://developer.microsoft.com/microsoft-edge/webview2/ and run this installer again."
  webview2_ok:
FunctionEnd


; Refuse install directories that are not a dedicated app folder:
; a drive root, the profile, AppData, Windows or Program Files
; would make install overwrite unrelated files and uninstall
; delete from a shared folder. Silent installs bypass the
; directory page, so the install section checks again.
!macro CheckInstDir un
Function ${un}CheckInstDir
  StrCmp $INSTDIR "" bad
  StrLen $0 $INSTDIR
  IntCmp $0 4 len_ok bad len_ok
  len_ok:
  ; UNC and relative paths: per-user install must be a local
  ; drive path (a share/relative dir makes uninstall delete
  ; semantics and autostart paths meaningless).
  StrCpy $2 $INSTDIR 2
  StrCmp $2 "\\" bad
  StrCpy $2 $INSTDIR 1 1
  StrCmp $2 ":" 0 bad
  ; Third character must be a backslash: drive-relative
  ; (C:Jarvis) resolves against the caller's cwd on that
  ; drive, and forward-slash roots (C:/Windows/Jarvis)
  ; bypass every backslash prefix guard below.
  StrCpy $2 $INSTDIR 1 2
  StrCmp $2 "\" drive_ok bad
  drive_ok:
  ; Scan the rest: no forward slashes (mixed separators
  ; bypass the prefix guards), no extra colons (NTFS ADS),
  ; no dot segments (C:\Jarvis\..\Windows resolves outside
  ; every guard), no trailing dot/space (Windows strips
  ; them, aliasing a different folder than named).
  StrLen $0 $INSTDIR
  IntOp $5 $0 - 1
  StrCpy $3 $INSTDIR 1 $5
  StrCmp $3 "." bad
  StrCmp $3 " " bad
  IntOp $5 2 + 0
  scan_loop:
    IntCmp $5 $0 scan_done scan_char scan_done
  scan_char:
    StrCpy $3 $INSTDIR 1 $5
    StrCmp $3 "/" bad
    StrCmp $3 ":" bad
    StrCmp $3 "." 0 scan_next
    IntOp $6 $5 - 1
    StrCpy $4 $INSTDIR 1 $6
    StrCmp $4 "\" bad
  scan_next:
    IntOp $5 $5 + 1
    Goto scan_loop
  scan_done:
  StrCmp $INSTDIR $PROFILE bad
  StrCmp $INSTDIR "$PROFILE\" bad
  StrCmp $INSTDIR "$LOCALAPPDATA\" bad
  StrCmp $INSTDIR $APPDATA bad
  StrCmp $INSTDIR $LOCALAPPDATA bad
  StrCmp $INSTDIR $WINDIR bad
  StrCmp $INSTDIR $PROGRAMFILES bad
  StrCmp $INSTDIR $PROGRAMFILES64 bad
  StrCmp $INSTDIR $SMPROGRAMS bad
  ; Prefix guards (separator-aware, so C:\WindowsEvil is not
  ; Windows): subfolders of Windows, Program Files (both),
  ; roaming AppData (profile data lives there; installing
  ; into $APPDATA\Jarvis would mix program and profile and
  ; uninstall would delete from the data tree) and the Start
  ; Menu are refused. $LOCALAPPDATA\Programs is the default
  ; and stays allowed.
  StrLen $1 $WINDIR
  IntOp $1 $1 + 1
  StrCpy $2 $INSTDIR $1
  StrCmp $2 "$WINDIR\" bad
  StrLen $1 $PROGRAMFILES
  IntOp $1 $1 + 1
  StrCpy $2 $INSTDIR $1
  StrCmp $2 "$PROGRAMFILES\" bad
  StrLen $1 $PROGRAMFILES64
  IntOp $1 $1 + 1
  StrCpy $2 $INSTDIR $1
  StrCmp $2 "$PROGRAMFILES64\" bad
  StrLen $1 $APPDATA
  IntOp $1 $1 + 1
  StrCpy $2 $INSTDIR $1
  StrCmp $2 "$APPDATA\" bad
  StrLen $1 $SMPROGRAMS
  IntOp $1 $1 + 1
  StrCpy $2 $INSTDIR $1
  StrCmp $2 "$SMPROGRAMS\" bad
  Goto ok
  bad:
    Abort "Refusing $INSTDIR as the JARVIS install folder: choose a dedicated JARVIS folder (default $LOCALAPPDATA\Programs\Jarvis). Nothing was changed."
  ok:
FunctionEnd
!macroend
!insertmacro CheckInstDir ""
!insertmacro CheckInstDir "un."

Function .onVerifyInstDir
  Call CheckInstDir
FunctionEnd

Section "JARVIS" SecMain
  Call CheckInstDir
  Call CheckNotRunning
  Call CheckWebView2
  ; Downgrade guard: silently replacing a newer install with
  ; an older shell/daemon pair breaks profile/updater state.
  ReadRegStr $3 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" "DisplayVersion"
  StrCmp $3 "" version_ok
  ${VersionCompare} $3 "${JARVIS_VERSION}" $4
  IntCmp $4 1 0 version_ok version_ok
    Abort "A newer JARVIS ($3) is already installed; refusing to downgrade to ${JARVIS_VERSION}."
  version_ok:
  SetOverwrite on
  ClearErrors
  SetOutPath "$INSTDIR"
  File "..\shell\src-tauri\target\release\Jarvis.exe"
  IfErrors 0 +2
    Abort "Could not write $INSTDIR\Jarvis.exe (locked or not writable); install aborted, nothing registered."
  ClearErrors
  ; Upgrade: clear the previous sidecar first so stale
  ; modules from an older version cannot ride beside the
  ; new daemon (mixed-version install). Only when our own
  ; daemon exe proves this folder is ours; profile data
  ; lives under $APPDATA and is never touched here.
  IfFileExists "$INSTDIR\jarvis-daemon\jarvis-daemon.exe" 0 +2
    RMDir /r "$INSTDIR\jarvis-daemon"
  SetOutPath "$INSTDIR\jarvis-daemon"
  File /r "..\dist\jarvis-daemon\*.*"
  IfErrors 0 +2
    Abort "Could not write the daemon sidecar under $INSTDIR\jarvis-daemon; install aborted."
  ClearErrors
  SetOutPath "$INSTDIR"
  ; Docs/licence notices ship with the app; profile data does not.
  File "..\NOTICE.md"
  File "..\LICENSE"
  File "..\README.md"
  IfErrors 0 +2
    Abort "Could not write licence/readme files under $INSTDIR; install aborted."
  ClearErrors
  WriteUninstaller "$INSTDIR\uninstall.exe"
  IfErrors 0 +2
    Abort "Could not write the uninstaller under $INSTDIR; install aborted."
  WriteRegStr HKCU "Software\Jarvis" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayName" "JARVIS"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayVersion" "${JARVIS_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "Publisher" "JARVIS"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayIcon" "$INSTDIR\Jarvis.exe"
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "EstimatedSize" $0
  ; Quoted: an install path with spaces must not split into a
  ; bogus program + arguments when Windows runs the uninstaller.
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "NoRepair" 1
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortcut "$SMPROGRAMS\JARVIS.lnk" "$INSTDIR\Jarvis.exe"
  IfErrors 0 +2
    DetailPrint "Warning: could not create the Start Menu shortcut."
  ; Profile root created empty; onboarding fills it. No personal
  ; data, keys or models are bundled in the installer.
  CreateDirectory "$APPDATA\Jarvis\Profiles"
  CreateDirectory "$APPDATA\Jarvis\Models"
SectionEnd

Section "Uninstall"
  ; Remove program files only. %APPDATA%\Jarvis (profiles, memory,
  ; queue) is the user's data and survives uninstall by default:
  ; nothing under $APPDATA is deleted here, ever.
  ;
  ; Guard the recursive delete: $INSTDIR comes from the registry
  ; / directory page, so only proceed when it really is a JARVIS
  ; install (our uninstaller + shell or sidecar present). This
  ; stops a tampered/mistyped InstallDir from turning
  ; RMDir /r into deleting an unrelated user folder.
  ; Same directory guards as install (UNC/relative, drive
  ; root, profile/AppData/Windows/Program Files/Start Menu
  ; and their subfolders): $INSTDIR here comes from the
  ; registry, and a tampered value must not aim the deletes
  ; below at a shared folder.
  Call un.CheckInstDir
  IfFileExists "$INSTDIR\uninstall.exe" +2 0
    Abort "JARVIS uninstaller not found in $INSTDIR; refusing to delete."
  IfFileExists "$INSTDIR\Jarvis.exe" guard_ok 0
  IfFileExists "$INSTDIR\jarvis-daemon\jarvis-daemon.exe" guard_ok 0
    Abort "No JARVIS program files in $INSTDIR; refusing to delete."
  guard_ok:
  Call un.CheckNotRunning
  ; Remove the JARVIS-owned logon task first so the daemon does
  ; not restart at next logon pointing at deleted files. Absent
  ; task (autostart never enabled) is fine; only this exact
  ; task name is touched.
  nsExec::ExecToLog 'schtasks /Delete /TN "JARVIS Daemon" /F'
  Pop $0
  DetailPrint "Autostart task removal exit code: $0 (non-zero = task was not present)"
  Delete "$SMPROGRAMS\JARVIS.lnk"
  ClearErrors
  RMDir /r "$INSTDIR\jarvis-daemon"
  Delete "$INSTDIR\Jarvis.exe"
  Delete "$INSTDIR\NOTICE.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\README.md"
  IfErrors 0 +2
    Abort "Some JARVIS program files could not be deleted (locked?); uninstall stopped before removing the uninstaller/registry so it can be retried."
  Delete "$INSTDIR\uninstall.exe"
  ; Non-recursive: removes $INSTDIR only if now empty, so files
  ; the user added there are never deleted.
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis"
  ; Only our InstallDir value; other Software\Jarvis settings
  ; (if any ever exist) are not ours to wipe.
  DeleteRegValue HKCU "Software\Jarvis" "InstallDir"
  DeleteRegKey /ifempty HKCU "Software\Jarvis"
  DetailPrint "Profile data kept in $APPDATA\Jarvis (delete manually for a full wipe)."
SectionEnd

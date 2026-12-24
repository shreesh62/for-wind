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
Name "JARVIS"
; Explicit: repo root, where docs/hash steps look for it.
OutFile "..\Jarvis-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Jarvis"
InstallDirRegKey HKCU "Software\Jarvis" "InstallDir"
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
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


; Refuse install directories that are not a dedicated app folder:
; a drive root, the profile, AppData, Windows or Program Files
; would make install overwrite unrelated files and uninstall
; delete from a shared folder. Silent installs bypass the
; directory page, so the install section checks again.
Function CheckInstDir
  StrCmp $INSTDIR "" bad
  StrLen $0 $INSTDIR
  IntCmp $0 4 len_ok bad len_ok
  len_ok:
  StrCmp $INSTDIR $PROFILE bad
  StrCmp $INSTDIR $APPDATA bad
  StrCmp $INSTDIR $LOCALAPPDATA bad
  StrCmp $INSTDIR $WINDIR bad
  StrCmp $INSTDIR $PROGRAMFILES bad
  StrCmp $INSTDIR $PROGRAMFILES64 bad
  StrCmp $INSTDIR $SMPROGRAMS bad
  ; Prefix guards: subfolders of Windows/Program Files too.
  StrLen $1 $WINDIR
  StrCpy $2 $INSTDIR $1
  StrCmp $2 $WINDIR bad
  StrLen $1 $PROGRAMFILES
  StrCpy $2 $INSTDIR $1
  StrCmp $2 $PROGRAMFILES bad
  Goto ok
  bad:
    Abort "Refusing to install into $INSTDIR: choose a dedicated JARVIS folder (default $LOCALAPPDATA\Programs\Jarvis)."
  ok:
FunctionEnd

Function .onVerifyInstDir
  Call CheckInstDir
FunctionEnd

Section "JARVIS" SecMain
  Call CheckInstDir
  SetOutPath "$INSTDIR"
  File "..\shell\src-tauri\target\release\Jarvis.exe"
  SetOutPath "$INSTDIR\jarvis-daemon"
  File /r "..\dist\jarvis-daemon\*.*"
  SetOutPath "$INSTDIR"
  ; Docs/licence notices ship with the app; profile data does not.
  File "..\NOTICE.md"
  File "..\LICENSE"
  File "..\README.md"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\Jarvis" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayName" "JARVIS"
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
  CreateShortcut "$SMPROGRAMS\JARVIS.lnk" "$INSTDIR\Jarvis.exe"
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
  StrLen $0 $INSTDIR
  IntCmp $0 4 un_len_ok 0 un_len_ok
    Abort "Refusing to delete from drive-root install dir $INSTDIR."
  un_len_ok:
  StrCmp $INSTDIR $PROFILE 0 +2
    Abort "Refusing to delete from profile folder $INSTDIR."
  StrCmp $INSTDIR $WINDIR 0 +2
    Abort "Refusing to delete from Windows folder $INSTDIR."
  StrCmp $INSTDIR $APPDATA 0 +2
    Abort "Refusing to delete from AppData folder $INSTDIR."
  StrCmp $INSTDIR $LOCALAPPDATA 0 +2
    Abort "Refusing to delete from LocalAppData folder $INSTDIR."
  StrCmp $INSTDIR $PROGRAMFILES 0 +2
    Abort "Refusing to delete from Program Files folder $INSTDIR."
  StrCmp $INSTDIR $PROGRAMFILES64 0 +2
    Abort "Refusing to delete from Program Files folder $INSTDIR."
  StrCmp $INSTDIR $SMPROGRAMS 0 +2
    Abort "Refusing to delete from Start Menu folder $INSTDIR."
  IfFileExists "$INSTDIR\uninstall.exe" +2 0
    Abort "JARVIS uninstaller not found in $INSTDIR; refusing to delete."
  IfFileExists "$INSTDIR\Jarvis.exe" guard_ok 0
  IfFileExists "$INSTDIR\jarvis-daemon\jarvis-daemon.exe" guard_ok 0
    Abort "No JARVIS program files in $INSTDIR; refusing to delete."
  guard_ok:
  ; Remove the JARVIS-owned logon task first so the daemon does
  ; not restart at next logon pointing at deleted files. Absent
  ; task (autostart never enabled) is fine; only this exact
  ; task name is touched.
  nsExec::ExecToLog 'schtasks /Delete /TN "JARVIS Daemon" /F'
  Pop $0
  DetailPrint "Autostart task removal exit code: $0 (non-zero = task was not present)"
  Delete "$SMPROGRAMS\JARVIS.lnk"
  RMDir /r "$INSTDIR\jarvis-daemon"
  Delete "$INSTDIR\Jarvis.exe"
  Delete "$INSTDIR\NOTICE.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\README.md"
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

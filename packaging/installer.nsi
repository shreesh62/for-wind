; JARVIS per-user NSIS installer (slice 8).
; No admin, no service: installs under %LOCALAPPDATA%\Programs\Jarvis,
; profile data lives in %APPDATA%\Jarvis and is KEPT on uninstall
; unless the user explicitly deletes it. Daemon autostart is a
; Task Scheduler logon task in the interactive session (created by
; first-run onboarding), never a Windows service. Unsigned builds
; trigger SmartScreen: document More info -> Run anyway for early
; builds; never disable SmartScreen globally.
; Build (Windows): makensis packaging\installer.nsi
; Inputs expected beside this script at build time:
;   ..\shell\src-tauri\target\release\Jarvis.exe   (Tauri shell)
;   ..\dist\jarvis-daemon\                          (PyInstaller sidecar)

Unicode True
RequestExecutionLevel user
Name "JARVIS"
OutFile "Jarvis-Setup.exe"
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

Section "JARVIS" SecMain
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
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "UninstallString" "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "NoRepair" 1
  CreateShortcut "$SMPROGRAMS\JARVIS.lnk" "$INSTDIR\Jarvis.exe"
  ; Profile root created empty; onboarding fills it. No personal
  ; data, keys or models are bundled in the installer.
  CreateDirectory "$APPDATA\Jarvis\Profiles"
  CreateDirectory "$APPDATA\Jarvis\Models"
SectionEnd

Section "Uninstall"
  ; Remove program files only. %APPDATA%\Jarvis (profiles, memory,
  ; queue) is the user's data and survives uninstall by default.
  RMDir /r "$INSTDIR\jarvis-daemon"
  Delete "$INSTDIR\Jarvis.exe"
  Delete "$INSTDIR\NOTICE.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\JARVIS.lnk"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis"
  DeleteRegKey HKCU "Software\Jarvis"
  DetailPrint "Profile data kept in $APPDATA\Jarvis (delete manually for a full wipe)."
SectionEnd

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
  ; No pipe: a pipeline's exit code is the last command's,
  ; so a failed tasklist feeding an empty find read as
  ; "not running" (fail-open). Read tasklist's own code
  ; and output; anything but a clean listing aborts.
  nsExec::ExecToStack 'cmd /C tasklist /FI "IMAGENAME eq Jarvis.exe" /NH'
  Pop $0
  Pop $1
  IntCmp $0 1 check_failed shell_output check_failed
  shell_output:
  ${StrStr} $2 $1 "Jarvis.exe"
  StrCmp $2 "" daemon_check running
  daemon_check:
  nsExec::ExecToStack 'cmd /C tasklist /FI "IMAGENAME eq jarvis-daemon.exe" /NH'
  Pop $0
  Pop $1
  IntCmp $0 1 check_failed daemon_output check_failed
  daemon_output:
  ${StrStr} $2 $1 "jarvis-daemon.exe"
  StrCmp $2 "" not_running running
  check_failed:
  Abort "Could not verify whether JARVIS is running (tasklist check failed); nothing was changed."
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
  StrCmp $0 "" webview2_hkcu
  ${VersionCompare} $0 "1.0.0.0" $4
  IntCmp $4 2 webview2_hkcu webview2_ok webview2_ok
  webview2_hkcu:
  ReadRegStr $0 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-11D5-8B3B-00C04F79EF7C}" "pv"
  StrCmp $0 "" webview2_missing
  StrCmp $0 "0.0.0.0" webview2_missing
  ${VersionCompare} $0 "1.0.0.0" $4
  IntCmp $4 2 webview2_missing webview2_ok webview2_ok
  webview2_missing:
    Abort "Microsoft Edge WebView2 Runtime is not installed; JARVIS needs it. Install it from https://developer.microsoft.com/microsoft-edge/webview2/ and run this installer again. Nothing was changed."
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
  StrCmp $3 "\" bad
  IntOp $5 2 + 0
  scan_loop:
    IntCmp $5 $0 scan_done scan_char scan_done
  scan_char:
    StrCpy $3 $INSTDIR 1 $5
    StrCmp $3 "/" bad
    StrCmp $3 ":" bad
    StrCmp $3 "*" bad
    StrCmp $3 "?" bad
    StrCmp $3 "<" bad
    StrCmp $3 ">" bad
    StrCmp $3 "|" bad
    ; A separator right after a dot/space ends a segment
    ; Windows strips (C:\Windows.\Jarvis, C:\Jarvis \evil
    ; alias past every prefix guard below), and a doubled
    ; separator is an empty segment Windows collapses
    ; (C:\\Windows\Jarvis). Both are refused, not resolved.
    StrCmp $3 "\" 0 scan_dot
    IntOp $6 $5 - 1
    StrCpy $4 $INSTDIR 1 $6
    StrCmp $4 "." bad
    StrCmp $4 " " bad
    StrCmp $4 "\" bad
    Goto scan_next
  scan_dot:
    StrCmp $3 "." 0 scan_next
    IntOp $6 $5 - 1
    StrCpy $4 $INSTDIR 1 $6
    StrCmp $4 "\" bad
  scan_next:
    IntOp $5 $5 + 1
    Goto scan_loop
  scan_done:
  ; Shared all-users folders: a per-user installer must
  ; not write/delete in ProgramData or Public.
  StrCpy $7 $INSTDIR 2
  StrCpy $2 $INSTDIR 15
  StrCmp $2 "$7\ProgramData\" bad
  StrCmp $INSTDIR "$7\ProgramData" bad
  StrCpy $2 $INSTDIR 16
  StrCmp $2 "$7\Users\Public\" bad
  StrCmp $INSTDIR "$7\Users\Public" bad
  ; Default/All Users profiles, the legacy profile root
  ; and system folders are shared state too: installing
  ; or deleting there is never a per-user install.
  StrCpy $2 $INSTDIR 17
  StrCmp $2 "$7\Users\Default\" bad
  StrCmp $INSTDIR "$7\Users\Default" bad
  StrCpy $2 $INSTDIR 19
  StrCmp $2 "$7\Users\All Users\" bad
  StrCmp $INSTDIR "$7\Users\All Users" bad
  StrCpy $2 $INSTDIR 26
  StrCmp $2 "$7\Documents and Settings\" bad
  StrCmp $INSTDIR "$7\Documents and Settings" bad
  StrCpy $2 $INSTDIR 29
  StrCmp $2 "$7\System Volume Information\" bad
  StrCmp $INSTDIR "$7\System Volume Information" bad
  StrCpy $2 $INSTDIR 16
  StrCmp $2 "$7\$$Recycle.Bin\" bad
  StrCmp $INSTDIR "$7\$$Recycle.Bin" bad
  ; Reserved device segments (CON, COM1, CONIN$, ...) name
  ; a device, not the folder a reviewer reads.
  ${StrStr} $2 $INSTDIR "\CON\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\CON."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 4 -4
  StrCmp $2 "\CON" bad
  ${StrStr} $2 $INSTDIR "\PRN\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\PRN."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 4 -4
  StrCmp $2 "\PRN" bad
  ${StrStr} $2 $INSTDIR "\AUX\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\AUX."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 4 -4
  StrCmp $2 "\AUX" bad
  ${StrStr} $2 $INSTDIR "\NUL\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\NUL."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 4 -4
  StrCmp $2 "\NUL" bad
  ${StrStr} $2 $INSTDIR "\CONIN$$\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\CONIN$$."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 7 -7
  StrCmp $2 "\CONIN$$" bad
  ${StrStr} $2 $INSTDIR "\CONOUT$$\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\CONOUT$$."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 8 -8
  StrCmp $2 "\CONOUT$$" bad
  ${StrStr} $2 $INSTDIR "\CLOCK$$\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\CLOCK$$."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 7 -7
  StrCmp $2 "\CLOCK$$" bad
  ${StrStr} $2 $INSTDIR "\COM0\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM0."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM0" bad
  ${StrStr} $2 $INSTDIR "\COM1\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM1."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM1" bad
  ${StrStr} $2 $INSTDIR "\COM2\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM2."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM2" bad
  ${StrStr} $2 $INSTDIR "\COM3\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM3."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM3" bad
  ${StrStr} $2 $INSTDIR "\COM4\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM4."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM4" bad
  ${StrStr} $2 $INSTDIR "\COM5\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM5."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM5" bad
  ${StrStr} $2 $INSTDIR "\COM6\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM6."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM6" bad
  ${StrStr} $2 $INSTDIR "\COM7\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM7."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM7" bad
  ${StrStr} $2 $INSTDIR "\COM8\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM8."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM8" bad
  ${StrStr} $2 $INSTDIR "\COM9\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM9."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM9" bad
  ${StrStr} $2 $INSTDIR "\LPT0\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT0."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT0" bad
  ${StrStr} $2 $INSTDIR "\LPT1\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT1."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT1" bad
  ${StrStr} $2 $INSTDIR "\LPT2\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT2."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT2" bad
  ${StrStr} $2 $INSTDIR "\LPT3\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT3."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT3" bad
  ${StrStr} $2 $INSTDIR "\LPT4\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT4."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT4" bad
  ${StrStr} $2 $INSTDIR "\LPT5\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT5."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT5" bad
  ${StrStr} $2 $INSTDIR "\LPT6\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT6."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT6" bad
  ${StrStr} $2 $INSTDIR "\LPT7\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT7."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT7" bad
  ${StrStr} $2 $INSTDIR "\LPT8\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT8."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT8" bad
  ${StrStr} $2 $INSTDIR "\LPT9\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT9."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT9" bad
  ; Superscript-digit spellings (COM¹, LPT², COM³) are
  ; the same devices to Windows path handling.
  ${StrStr} $2 $INSTDIR "\COM¹\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM¹."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM¹" bad
  ${StrStr} $2 $INSTDIR "\COM²\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM²."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM²" bad
  ${StrStr} $2 $INSTDIR "\COM³\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\COM³."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\COM³" bad
  ${StrStr} $2 $INSTDIR "\LPT¹\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT¹."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT¹" bad
  ${StrStr} $2 $INSTDIR "\LPT²\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT²."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT²" bad
  ${StrStr} $2 $INSTDIR "\LPT³\"
  StrCmp $2 "" 0 bad
  ${StrStr} $2 $INSTDIR "\LPT³."
  StrCmp $2 "" 0 bad
  StrCpy $2 $INSTDIR 5 -5
  StrCmp $2 "\LPT³" bad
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
    Abort "A newer JARVIS ($3) is already installed; refusing to downgrade to ${JARVIS_VERSION}. Nothing was changed."
  version_ok:
  ; Single-folder identity: an existing install registered
  ; in another folder must be upgraded there or uninstalled
  ; first. Installing a second copy elsewhere orphans the
  ; old program files and leaves the autostart task and
  ; shortcut pointing at the old daemon. A stale registry
  ; value whose uninstaller is gone does not block a fresh
  ; install.
  ReadRegStr $5 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" "InstallLocation"
  StrCmp $5 "" location_ok
  ; Alias spellings of the same folder (forward slashes,
  ; trailing slash) are an upgrade there, not a second
  ; folder. StrCmp itself is case-insensitive.
  ${WordReplace} $5 "/" "\" "+" $5
  StrLen $6 $5
  IntOp $6 $6 - 1
  StrCpy $7 $5 1 $6
  StrCmp $7 "\" 0 +2
    StrCpy $5 $5 $6
  StrCmp $5 $INSTDIR location_ok
  IfFileExists "$5\uninstall.exe" 0 +2
    Abort "JARVIS is already installed in $5. Install there to upgrade it, or uninstall it first; refusing a second install folder. Nothing was changed."
  IfFileExists "$5\Jarvis.exe" 0 location_ok
    Abort "JARVIS is already installed in $5. Install there to upgrade it, or uninstall it first; refusing a second install folder. Nothing was changed."
  location_ok:
  ; The Software\Jarvis InstallDir registration is a
  ; second single-folder record (crazy293): if the
  ; Uninstall key was removed but this still names a
  ; live install elsewhere, a second folder orphans it.
  ReadRegStr $8 HKCU "Software\Jarvis" "InstallDir"
  StrCmp $8 "" installdir_ok
  ${WordReplace} $8 "/" "\" "+" $8
  StrLen $6 $8
  IntOp $6 $6 - 1
  StrCpy $7 $8 1 $6
  StrCmp $7 "\" 0 +2
    StrCpy $8 $8 $6
  StrCmp $8 $INSTDIR installdir_ok
  IfFileExists "$8\uninstall.exe" 0 +2
    Abort "JARVIS is already installed in $8. Install there to upgrade it, or uninstall it first; refusing a second install folder. Nothing was changed."
  IfFileExists "$8\Jarvis.exe" 0 installdir_ok
    Abort "JARVIS is already installed in $8. Install there to upgrade it, or uninstall it first; refusing a second install folder. Nothing was changed."
  installdir_ok:
  SetOverwrite on
  ClearErrors
  SetOutPath "$INSTDIR"
  File "..\shell\src-tauri\target\release\Jarvis.exe"
  IfErrors 0 +2
    Abort "Could not write $INSTDIR\Jarvis.exe (locked or not writable); install aborted. This may be a partial upgrade with no rollback: close JARVIS and run this installer again to finish it."
  ClearErrors
  ; Upgrade: clear the previous sidecar first so stale
  ; modules from an older version cannot ride beside the
  ; new daemon (mixed-version install). Only when our own
  ; daemon exe proves this folder is ours; profile data
  ; lives under $APPDATA and is never touched here.
  ; User data inside the sidecar folder is never
  ; cleared with it (crazy293): a .env/memory there is
  ; the user's, so refuse and let them move it first.
  IfFileExists "$INSTDIR\jarvis-daemon\.env" 0 +2
    Abort "Found $INSTDIR\jarvis-daemon\.env inside the daemon folder; move it to $INSTDIR\.env and run this installer again. This is a partial upgrade with no rollback (the shell may already be updated): run this installer again to finish it."
  IfFileExists "$INSTDIR\jarvis-daemon\memory\*.*" 0 +2
    Abort "Found memory data inside $INSTDIR\jarvis-daemon\memory; move it under $APPDATA\Jarvis and run this installer again. This is a partial upgrade with no rollback (the shell may already be updated): run this installer again to finish it."
  IfFileExists "$INSTDIR\jarvis-daemon\jarvis-daemon.exe" 0 +2
    RMDir /r "$INSTDIR\jarvis-daemon"
  SetOutPath "$INSTDIR\jarvis-daemon"
  File /r "..\dist\jarvis-daemon\*.*"
  IfErrors 0 +2
    Abort "Could not write the daemon sidecar under $INSTDIR\jarvis-daemon; install aborted. This is a partial upgrade with no rollback (the shell may already be updated and the old sidecar already cleared): close JARVIS and run this installer again to finish the upgrade."
  ClearErrors
  SetOutPath "$INSTDIR"
  ; Docs/licence notices ship with the app; profile data does not.
  File "..\NOTICE.md"
  File "..\LICENSE"
  File "..\README.md"
  IfErrors 0 +2
    Abort "Could not write licence/readme files under $INSTDIR; install aborted. This is a partial upgrade with no rollback (shell and daemon may already be updated): run this installer again to finish it."
  ClearErrors
  WriteUninstaller "$INSTDIR\uninstall.exe"
  IfErrors 0 +2
    Abort "Could not write the uninstaller under $INSTDIR; install aborted. This is a partial upgrade with no rollback (shell and daemon may already be updated): run this installer again to finish it."
  ClearErrors
  WriteRegStr HKCU "Software\Jarvis" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayName" "JARVIS"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayVersion" "${JARVIS_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "Publisher" "JARVIS"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" \
    "DisplayIcon" '"$INSTDIR\Jarvis.exe",0'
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
  IfErrors 0 +2
    Abort "Program files were written but JARVIS could not register itself (registry write failed); this is a partial upgrade with no rollback: run this installer again so uninstall/upgrade identity is recorded."
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortcut "$SMPROGRAMS\JARVIS.lnk" "$INSTDIR\Jarvis.exe"
  IfErrors 0 +2
    DetailPrint "Warning: could not create the Start Menu shortcut."
  ; Profile root created empty; onboarding fills it. No personal
  ; data, keys or models are bundled in the installer.
  ClearErrors
  CreateDirectory "$APPDATA\Jarvis\Profiles"
  CreateDirectory "$APPDATA\Jarvis\Models"
  IfErrors 0 +2
    DetailPrint "Warning: could not create the profile folder under $APPDATA\Jarvis; onboarding may fail until it exists."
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
    Abort "JARVIS uninstaller not found in $INSTDIR; refusing to delete. Nothing was deleted."
  IfFileExists "$INSTDIR\Jarvis.exe" guard_ok 0
  IfFileExists "$INSTDIR\jarvis-daemon\jarvis-daemon.exe" guard_ok 0
    Abort "No JARVIS program files in $INSTDIR; refusing to delete. Nothing was deleted."
  guard_ok:
  ; Registry identity cross-check: the registered
  ; InstallLocation must name this same folder (alias
  ; spellings normalised). Files named like ours in an
  ; unregistered folder are not proof of an install.
  ReadRegStr $5 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis" "InstallLocation"
  ${WordReplace} $5 "/" "\" "+" $5
  StrLen $6 $5
  IntOp $6 $6 - 1
  StrCpy $7 $5 1 $6
  StrCmp $7 "\" 0 +2
    StrCpy $5 $5 $6
  StrCmp $5 $INSTDIR location_ok
    Abort "Registered JARVIS InstallLocation ($5) does not match $INSTDIR; refusing to delete. Nothing was deleted."
  location_ok:
  Call un.CheckNotRunning
  ; Remove the JARVIS-owned logon task first so the daemon does
  ; not restart at next logon pointing at deleted files. Verify
  ; before deleting: the task must actually run our daemon
  ; (a same-named task of the user's is not ours to remove),
  ; and absence must be schtasks saying so, not any nonzero
  ; exit code (access-denied is unknown, not gone).
  nsExec::ExecToStack 'schtasks /Query /TN "JARVIS Daemon" /FO LIST /V'
  Pop $0
  Pop $1
  IntCmp $0 0 task_present task_absent_check task_absent_check
  task_absent_check:
  ${StrStr} $2 $1 "cannot find"
  StrCmp $2 "" 0 task_gone
  ${StrStr} $2 $1 "does not exist"
  StrCmp $2 "" 0 task_gone
    Abort "Could not verify whether the JARVIS autostart task exists; uninstall stopped before deleting anything so it can be retried."
  task_present:
  ; Bound to this install's daemon (crazy293), or the
  ; python -m friday.daemon form: the name anywhere in
  ; verbose output (description, start-in) is not proof.
  ${StrStr} $2 $1 "$INSTDIR\jarvis-daemon\jarvis-daemon.exe"
  StrCmp $2 "" 0 task_delete
  ${StrStr} $2 $1 "-m friday.daemon"
  StrCmp $2 "" 0 task_delete
    Abort "A task named JARVIS Daemon exists but does not run jarvis-daemon.exe; refusing to delete another program's task or files. Nothing was deleted."
  task_delete:
  nsExec::ExecToLog 'schtasks /Delete /TN "JARVIS Daemon" /F'
  Pop $0
  DetailPrint "Autostart task removal exit code: $0"
  nsExec::ExecToStack 'schtasks /Query /TN "JARVIS Daemon" /FO LIST'
  Pop $0
  Pop $1
  IntCmp $0 0 task_still task_verify_gone task_verify_gone
  task_verify_gone:
  ${StrStr} $2 $1 "cannot find"
  StrCmp $2 "" 0 task_gone
  ${StrStr} $2 $1 "does not exist"
  StrCmp $2 "" 0 task_gone
    Abort "Could not verify the JARVIS autostart task was removed; uninstall stopped before deleting program files so it can be retried."
  task_still:
    Abort "The JARVIS autostart task still present after removal; uninstall stopped before deleting program files so it can be retried."
  task_gone:
  ClearErrors
  Delete "$SMPROGRAMS\JARVIS.lnk"
  IfErrors 0 +2
    DetailPrint "Warning: could not remove the Start Menu shortcut."
  ClearErrors
  RMDir /r "$INSTDIR\jarvis-daemon"
  Delete "$INSTDIR\Jarvis.exe"
  Delete "$INSTDIR\NOTICE.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\README.md"
  IfErrors 0 +2
    Abort "Some JARVIS program files could not be deleted (locked?); this is a partial uninstall with no rollback (the autostart task/shortcut and some files may already be removed): uninstall stopped before removing the uninstaller/registry so it can be retried."
  ClearErrors
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis"
  ; Only our InstallDir value; other Software\Jarvis settings
  ; (if any ever exist) are not ours to wipe.
  DeleteRegValue HKCU "Software\Jarvis" "InstallDir"
  DeleteRegKey /ifempty HKCU "Software\Jarvis"
  IfErrors 0 +2
    Abort "Program files were removed but JARVIS could not remove its registry entries; this is a partial uninstall with no rollback: uninstall stopped before removing the uninstaller so it can be retried."
  Delete "$INSTDIR\uninstall.exe"
  ; Non-recursive: removes $INSTDIR only if now empty, so files
  ; the user added there are never deleted.
  RMDir "$INSTDIR"
  DetailPrint "Profile data kept in $APPDATA\Jarvis (delete manually for a full wipe)."
SectionEnd

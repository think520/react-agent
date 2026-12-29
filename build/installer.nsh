; Bobodan Windows NSIS Installer Script — 5 Iron Laws (W5-RC-01)
;
; Iron Law 1: CRCCheck off
;   Avoids false NSIS integrity failures on large desktop installers and under
;   Windows Defender / enterprise antivirus real-time scanning.
; Iron Law 2: AppContainer GPU 0x80000003 permission fix
;   Grants *S-1-15-2-2 (ALL APPLICATION PACKAGES) RX on $INSTDIR so Electron's
;   sandboxed Chromium GPU/renderer subprocesses never crash with 0x80000003.
; Iron Law 3: Scoped process termination ONLY under $INSTDIR
;   Stops old Bobodan / bobodan-server processes strictly filtered by
;   ExecutablePath prefix == $INSTDIR (never kills unrelated user Python jobs).
; Iron Law 4: Per-user installation (no UAC elevation required)
;   RequestExecutionLevel user — installs cleanly into user-writable directory.
; Iron Law 5: Uninstaller preserves all user data
;   Deletes ONLY $INSTDIR application binaries; NEVER deletes user libraries,
;   Documents\Bobodan 资料库, or %USERPROFILE%\.bobodan.

; === Iron Law 1: Disable NSIS CRC self-check ===
CRCCheck off

; === Iron Law 4: Per-user install without UAC ===
RequestExecutionLevel user

!macro BobodanStopScopedProcesses TAG
  ; === Iron Law 3: Kill ONLY processes whose ExecutablePath lives inside $INSTDIR ===
  ; Guard empty or non-existent $INSTDIR (e.g. fresh install during customInit).
  StrCmp "$INSTDIR" "" bobodan_stop_done_${TAG}
  IfFileExists "$INSTDIR\*.*" 0 bobodan_stop_done_${TAG}
  nsExec::ExecToLog `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$root = [System.IO.Path]::GetFullPath('$INSTDIR').TrimEnd([char]92) + [char]92; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"`
  bobodan_stop_done_${TAG}:
!macroend

!macro customInit
  !insertmacro BobodanStopScopedProcesses init
!macroend

!macro customInstall
  !insertmacro BobodanStopScopedProcesses install
  ; === Iron Law 2: AppContainer RX ACL for Chromium GPU sandbox (0x80000003 fix) ===
  nsExec::ExecToLog 'icacls "$INSTDIR" /grant *S-1-15-2-2:(OI)(CI)(RX) /T /C /Q'
!macroend

!macro customUnInit
  !insertmacro BobodanStopScopedProcesses uninit
!macroend

!macro customUnInstall
  ; === Iron Law 5: Uninstall removes ONLY $INSTDIR ===
  ; Explicitly preserve user data:
  ;   - %USERPROFILE%\.bobodan (provider config, preferences, library registry, backups)
  ;   - User library folders (e.g. Documents\Bobodan 资料库 or custom paths)
  ;   - %LOCALAPPDATA%\Bobodan\logs (diagnostics logs)
  StrCmp "$INSTDIR" "" bobodan_uninstall_done
  DetailPrint "Preserving user libraries and %USERPROFILE%\.bobodan..."
  RMDir /r "$INSTDIR"
  bobodan_uninstall_done:
!macroend

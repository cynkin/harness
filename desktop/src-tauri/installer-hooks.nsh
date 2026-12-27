; Install: write cuse.cmd into $INSTDIR (the `cuse` command: it runs the bundled server folder's
; program with `cli`, docs/designs/packages.md) and put $INSTDIR on the user's PATH (HKCU
; Environment Path, added once, then WM_SETTINGCHANGE so new terminals see it).
; Uninstall: remove cuse.cmd and that PATH entry, and delete the run records
; (%LOCALAPPDATA%\cuse\runs, agent/config.py RUNS_DIR), unless a newer setup runs the uninstaller to replace this copy.
; It also deletes the Windows tasks of cuse's schedules (CuseRemoveTasks): they start a program that is gone.
; Settings, keys and conversations in %APPDATA%\cuse are kept. An update runs the uninstaller
; too ($UpdateMode = 1); the runs, cuse.cmd and the PATH entry are kept then (the install that
; follows writes cuse.cmd again and finds the PATH entry in place).
;
; The Tauri resource folder "server/" lands in $INSTDIR\server, so cuse.cmd points there.
; NSIS strings are 1024 characters unless built large: a PATH that long is left alone, never
; written back cut short.

!define CUSE_PATH_LIMIT 1000

Function CuseBroadcastEnv
  System::Call 'USER32::SendMessageTimeout(i 0xffff, i 0x1A, i 0, t "Environment", i 2, i 5000, *i .r0)'
FunctionEnd

Function CuseAddToPath
  ReadRegStr $0 HKCU "Environment" "Path"
  StrLen $5 $0
  IntCmp $5 ${CUSE_PATH_LIMIT} 0 0 cuse_add_skip
  StrCpy $1 ";$0;"
  StrCpy $3 ";$INSTDIR;"
  StrLen $4 $3
  StrLen $5 $1
  StrCpy $6 0
  cuse_add_scan:
    IntCmp $6 $5 cuse_add_write cuse_add_scan_go cuse_add_write
    cuse_add_scan_go:
    StrCpy $7 $1 $4 $6
    StrCmp $7 $3 cuse_add_skip
    IntOp $6 $6 + 1
    Goto cuse_add_scan
  cuse_add_write:
    StrCmp $0 "" 0 cuse_add_append
      StrCpy $0 "$INSTDIR"
      Goto cuse_add_store
    cuse_add_append:
    StrCpy $8 $0 1 -1
    StrCmp $8 ";" 0 +3
      StrCpy $0 "$0$INSTDIR"
      Goto cuse_add_store
    StrCpy $0 "$0;$INSTDIR"
  cuse_add_store:
    WriteRegExpandStr HKCU "Environment" "Path" "$0"
    Call CuseBroadcastEnv
  cuse_add_skip:
FunctionEnd

Function un.CuseBroadcastEnv
  System::Call 'USER32::SendMessageTimeout(i 0xffff, i 0x1A, i 0, t "Environment", i 2, i 5000, *i .r0)'
FunctionEnd

Function un.CuseRemoveFromPath
  ReadRegStr $0 HKCU "Environment" "Path"
  StrCmp $0 "" cuse_rm_done
  StrLen $5 $0
  IntCmp $5 ${CUSE_PATH_LIMIT} 0 0 cuse_rm_done
  StrCpy $1 ""
  StrCpy $2 "$0;"
  cuse_rm_loop:
    StrCmp $2 "" cuse_rm_end
    StrCpy $3 0
    cuse_rm_find:
      StrCpy $4 $2 1 $3
      StrCmp $4 ";" cuse_rm_seg
      IntOp $3 $3 + 1
      Goto cuse_rm_find
    cuse_rm_seg:
    StrCpy $4 $2 $3
    IntOp $3 $3 + 1
    StrCpy $2 $2 "" $3
    StrCmp $4 "" cuse_rm_loop
    StrCmp $4 "$INSTDIR" cuse_rm_loop
    StrCmp $1 "" 0 cuse_rm_join
      StrCpy $1 $4
      Goto cuse_rm_loop
    cuse_rm_join:
    StrCpy $1 "$1;$4"
    Goto cuse_rm_loop
  cuse_rm_end:
  StrCmp $1 $0 cuse_rm_done
  WriteRegExpandStr HKCU "Environment" "Path" "$1"
  Call un.CuseBroadcastEnv
  cuse_rm_done:
FunctionEnd

; The control program cuse carries (server\control) may still run, up to five minutes after its last use, and
; locks its files. Only a program started from this folder is stopped. The folder then goes: cuse
; does not start one with a file too many, such as one an older version had.
!macro CuseStopControl
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "Get-Process controld,control-worker -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.StartsWith('$INSTDIR\server\control\', [StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $$_.Id -Force; [void]$$_.WaitForExit(5000) }"`
  Pop $0
!macroend

; The Windows tasks this copy made (cuse/schedule.py: `cuse-<id>` running `<this server> run-scheduled <id>`), whoever's
; they are on this PC. Name, program and arguments must all fit: a task of another cuse or of the person stays.
!macro CuseRemoveTasks
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "Get-ScheduledTask -TaskPath '\' -TaskName 'cuse-*' -ErrorAction SilentlyContinue | Where-Object { $$_.TaskName -match '^cuse-[0-9a-f]{6}$$' -and ($$_.Actions.Execute -replace '\x22') -eq '$INSTDIR\server\cuse-server.exe' -and $$_.Actions.Arguments -eq ('run-scheduled ' + $$_.TaskName.Substring(5)) } | Unregister-ScheduledTask -Confirm:$$false"`
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  ; The older version's files go first: the new one's would lie among them, and no uninstaller knows them. cuse is closed before
  ; that (Tauri's own check, which comes only after this hook): whoever cancels there keeps a whole app.
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  !insertmacro CuseStopControl
  ${If} ${FileExists} "$INSTDIR\server\cuse-server.exe"
    RMDir /r "$INSTDIR\server"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; `cuse` in a terminal: cuse.cmd beside the server folder, and this folder on the user's PATH.
  FileOpen $9 "$INSTDIR\cuse.cmd" w
  FileWrite $9 `@"%~dp0server\cuse-cli.exe" cli %*$\r$\n`
  FileClose $9
  Call CuseAddToPath
  ; "cuse terminal" in the Start menu: `cuse window` opens cuse in a new Windows Terminal
  ; window (docs/designs/cli-site-design.md, "The window"); the helper's console starts minimized.
  SetOutPath "$PROFILE"
  CreateShortCut "$SMPROGRAMS\cuse terminal.lnk" "$INSTDIR\server\cuse-cli.exe" "cli window" "$INSTDIR\server\cuse-cli.exe" 0 SW_SHOWMINIMIZED
  SetOutPath "$INSTDIR"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro CuseStopControl
  ${If} $UpdateMode <> 1
    Delete "$INSTDIR\cuse.cmd"
    Delete "$SMPROGRAMS\cuse terminal.lnk"
    Call un.CuseRemoveFromPath
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; A newer setup that uninstalls this copy first runs it in place ($EXEDIR is $INSTDIR), without /UPDATE: the tasks and the runs,
  ; with the sign-ins in cuse's own browser, stay for the copy it installs next (issue 137). Uninstalled from Windows, the
  ; uninstaller runs from a temporary folder.
  ${If} $UpdateMode <> 1
  ${AndIf} $EXEDIR != $INSTDIR
    !insertmacro CuseRemoveTasks
    SetShellVarContext current
    RMDir /r "$LOCALAPPDATA\cuse\runs"
    RMDir "$LOCALAPPDATA\cuse"
    SetShellVarContext all
  ${EndIf}
!macroend

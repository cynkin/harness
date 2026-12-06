; Install: write cuse.cmd into $INSTDIR (the `cuse` command: it runs the bundled server folder's
; program with `cli`, docs/designs/packages.md) and put $INSTDIR on the user's PATH (HKCU
; Environment Path, added once, then WM_SETTINGCHANGE so new terminals see it).
; Uninstall: remove cuse.cmd and that PATH entry, and delete the run records
; (%LOCALAPPDATA%\cuse\runs, agent/config.py RUNS_DIR).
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
  ${If} $UpdateMode <> 1
    Delete "$INSTDIR\cuse.cmd"
    Delete "$SMPROGRAMS\cuse terminal.lnk"
    Call un.CuseRemoveFromPath
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    RMDir /r "$LOCALAPPDATA\cuse\runs"
    RMDir "$LOCALAPPDATA\cuse"
    SetShellVarContext all
  ${EndIf}
!macroend

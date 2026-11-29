; Uninstall: delete the run records (%LOCALAPPDATA%\cuse\runs, agent/config.py RUNS_DIR).
; Settings, keys and conversations in %APPDATA%\cuse are kept. An update runs the uninstaller
; too ($UpdateMode = 1); the runs are kept then.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    RMDir /r "$LOCALAPPDATA\cuse\runs"
    RMDir "$LOCALAPPDATA\cuse"
    SetShellVarContext all
  ${EndIf}
!macroend

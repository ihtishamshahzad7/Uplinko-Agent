; Runs before the files are removed. An upgrade keeps the session; a real uninstall signs this computer out.
; Nothing on the server is touched.
!macro NSIS_HOOK_PREUNINSTALL
  ${If} $UpdateMode <> 1
    nsExec::Exec '"$INSTDIR\${MAINBINARYNAME}.exe" --forget-session'
    Pop $0
  ${EndIf}
!macroend

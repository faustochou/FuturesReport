; FuturesReport NSIS hooks (included by electron-builder).
;
; 1. Before installing over / uninstalling an existing copy, ask a running app to quit
;    cleanly (`FuturesReport.exe --quit`) so it can stop Neo4j, Ollama and the backend
;    itself. electron-builder's own check then force-closes anything still running
;    from $INSTDIR.
; 2. On a real uninstall (not an update), ask whether to delete the user's data in
;    %LOCALAPPDATA%\FuturesReport. The default (and silent /S) answer is to keep it.

!macro frQuitRunningApp
  ${if} ${FileExists} "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
    nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -C "$$d='$INSTDIR'; function Get-Ours { Get-CimInstance Win32_Process | ? { $$_.Path -and $$_.Path.StartsWith($$d, 'CurrentCultureIgnoreCase') } }; if (-not (Get-Ours)) { exit 0 }; Start-Process -FilePath (Join-Path $$d '${APP_EXECUTABLE_FILENAME}') -ArgumentList '--quit' -Wait; for ($$i = 0; $$i -lt 40; $$i++) { if (-not (Get-Ours)) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"`
    Pop $0
  ${endIf}
!macroend

!macro customInit
  !insertmacro frQuitRunningApp
!macroend

!macro customUnInit
  !insertmacro frQuitRunningApp
!macroend

!macro customUnInstall
  ${ifNot} ${isUpdated}
    ; electron-updater keeps a copy of the installer here (~1.3 GB) as the base for
    ; differential updates; it is a cache, not user data.
    RMDir /r "$LOCALAPPDATA\futuresreport-desktop-updater"
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "要一併刪除 FuturesReport 的資料嗎？（專案、報告、授權、已下載的 AI 模型）$\r$\n$LOCALAPPDATA\FuturesReport$\r$\n$\r$\n選「否」會保留資料，之後重新安裝可以繼續使用。$\r$\n$\r$\nAlso delete your FuturesReport data (projects, reports, licence, downloaded AI models)? Choose No to keep it for a later reinstall." /SD IDNO IDNO frKeepData
      RMDir /r "$LOCALAPPDATA\FuturesReport"
    frKeepData:
  ${endIf}
!macroend

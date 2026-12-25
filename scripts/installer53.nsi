Unicode true
Name "Freefall v66"
OutFile "Freefall-Setup-6601.exe"
RequestExecutionLevel user
SetCompressor /SOLID zlib
AutoCloseWindow true
Page instfiles
VIProductVersion "66.0.0.1"
VIAddVersionKey "ProductName" "Freefall"
VIAddVersionKey "FileDescription" "Freefall 6601 offline installation"
VIAddVersionKey "FileVersion" "66.0.0.1"
VIAddVersionKey "LegalCopyright" "Freefall"
Section
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\Freefall"
  File /r "payload\*.*"
  SetOutPath "$PLUGINSDIR\Freefall"
  ClearErrors
  ExecWait '"$OUTDIR\runtime\pythonw.exe" -I -X utf8 "$OUTDIR\scripts\setup22.py" --local' $0
  IfErrors failed
  IntCmp $0 0 done
  failed:
    MessageBox MB_ICONSTOP "Не удалось запустить установщик. Проверьте место на диске. / Setup failed. Check free disk space and try install-v66.cmd from the ZIP."
    SetErrorLevel 1
  done:
SectionEnd

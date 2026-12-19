Unicode true
Name "Freefall v53"
OutFile "Freefall-Setup-5301.exe"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32
AutoCloseWindow true
Page instfiles
VIProductVersion "53.0.0.1"
VIAddVersionKey "ProductName" "Freefall"
VIAddVersionKey "FileDescription" "Freefall 5301 offline installation"
VIAddVersionKey "FileVersion" "53.0.0.1"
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
    MessageBox MB_ICONSTOP "Не удалось запустить установщик. Проверьте доступное место и используйте install-v53.cmd в ZIP."
    SetErrorLevel 1
  done:
SectionEnd

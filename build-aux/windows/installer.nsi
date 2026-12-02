; SPDX-License-Identifier: GPL-3.0-or-later
; SPDX-FileCopyrightText: 2026 The Exqui Contributors

; Needs -DVERSION -DSOURCE (bundle dir) -DICON -DOUTFILE.
; .exqui opens with Exqui; .xlsx/.xlsm/.csv/.tsv only get "Open with".

Unicode true
!include "MUI2.nsh"

!define APPNAME "Exqui"
!define DEVELOPER "The Exqui Developers"
!define PROGID "Exqui.Workbook"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\io.github.p3732.exqui"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$PROGRAMFILES64\${APPNAME}"
RequestExecutionLevel admin
SetCompressor /SOLID lzma

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "FileDescription" "${APPNAME} Setup"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Copyright (C) ${DEVELOPER}"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\exqui.exe"

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "German"

!macro OpenWith ext
    WriteRegStr HKLM "Software\Classes\${ext}\OpenWithProgids" "${PROGID}" ""
!macroend
!macro UnOpenWith ext
    DeleteRegValue HKLM "Software\Classes\${ext}\OpenWithProgids" "${PROGID}"
!macroend

Section "Install"
    SetShellVarContext all
    SetRegView 64
    ; no stale modules or DLLs from an older version
    RMDir /r "$INSTDIR\_internal"
    SetOutPath "$INSTDIR"
    File /r "${SOURCE}\*.*"
    WriteUninstaller "$INSTDIR\uninstall.exe"
    CreateShortcut "$SMPROGRAMS\${APPNAME}.lnk" "$INSTDIR\exqui.exe"

    WriteRegStr HKLM "Software\${APPNAME}" "InstallDir" "$INSTDIR"
    WriteRegStr HKLM "Software\Classes\${PROGID}" "" "Exqui Workbook"
    WriteRegStr HKLM "Software\Classes\${PROGID}\DefaultIcon" "" "$INSTDIR\exqui.exe,0"
    WriteRegStr HKLM "Software\Classes\${PROGID}\shell\open\command" "" '"$INSTDIR\exqui.exe" "%1"'
    WriteRegStr HKLM "Software\Classes\.exqui" "" "${PROGID}"
    !insertmacro OpenWith ".exqui"
    !insertmacro OpenWith ".xlsx"
    !insertmacro OpenWith ".xlsm"
    !insertmacro OpenWith ".csv"
    !insertmacro OpenWith ".tsv"
    WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\App Paths\exqui.exe" "" "$INSTDIR\exqui.exe"

    WriteRegStr HKLM "${UNINSTKEY}" "DisplayName" "${APPNAME}"
    WriteRegStr HKLM "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKLM "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\exqui.exe"
    WriteRegStr HKLM "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
    WriteRegStr HKLM "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
    WriteRegDWORD HKLM "${UNINSTKEY}" "NoModify" 1
    WriteRegDWORD HKLM "${UNINSTKEY}" "NoRepair" 1

    ; SHCNE_ASSOCCHANGED
    System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

Section "Uninstall"
    SetShellVarContext all
    SetRegView 64
    Delete "$SMPROGRAMS\${APPNAME}.lnk"
    RMDir /r "$INSTDIR\_internal"
    Delete "$INSTDIR\exqui.exe"
    Delete "$INSTDIR\uninstall.exe"
    RMDir "$INSTDIR"

    !insertmacro UnOpenWith ".exqui"
    !insertmacro UnOpenWith ".xlsx"
    !insertmacro UnOpenWith ".xlsm"
    !insertmacro UnOpenWith ".csv"
    !insertmacro UnOpenWith ".tsv"
    ReadRegStr $0 HKLM "Software\Classes\.exqui" ""
    StrCmp $0 "${PROGID}" 0 +2
        DeleteRegKey HKLM "Software\Classes\.exqui"
    DeleteRegKey HKLM "Software\Classes\${PROGID}"
    DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\App Paths\exqui.exe"
    DeleteRegKey HKLM "Software\${APPNAME}"
    DeleteRegKey HKLM "${UNINSTKEY}"
    System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

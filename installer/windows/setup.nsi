Unicode true
ManifestDPIAware true
!include MUI2.nsh
!include x64.nsh
!include LogicLib.nsh
!include FileFunc.nsh
!include StrFunc.nsh
${StrStr}

Name "mochiOS SDK"
OutFile "mochiOS-SDK-Setup-x64.exe"
SetCompressor /SOLID lzma
BrandingText "mochiOS"
ShowInstDetails show
ShowUninstDetails show
!ifdef TEST
  RequestExecutionLevel user
  !define Hive HKCU
  !define Product "Software\mochiOS\SDKInstallerTest\Uninstall"
!else
  RequestExecutionLevel admin
  !define Hive HKLM
  !define Product "Software\Microsoft\Windows\CurrentVersion\Uninstall\mochiOS SDK"
!endif

!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_COMPONENTSPAGE_TEXT_TOP "$(Details)"
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckSelection
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Japanese"
!insertmacro MUI_LANGUAGE "English"

LangString Details ${LANG_JAPANESE} "インストールする SDK を選択してください。選択した SDK を $INSTDIR に配置し、コマンドの場所を PATH に追加します。"
LangString Details ${LANG_ENGLISH} "Select SDKs to install in $INSTDIR. Their command directories will be added to PATH."
LangString Empty ${LANG_JAPANESE} "SDK を 1 つ以上選択してください。"
LangString Empty ${LANG_ENGLISH} "Select at least one SDK."

!macro Init
    SetRegView 64
    ${IfNot} ${RunningX64}
        MessageBox MB_ICONSTOP "Windows x64 is required." /SD IDOK
        SetErrorLevel 1
        Quit
    ${EndIf}
    !ifdef TEST
        ReadEnvStr $INSTDIR "MOCHI_SDK_TEST_ROOT"
        StrCmp $INSTDIR "" 0 +2
        Quit
    !else
        StrCpy $INSTDIR "$PROGRAMFILES64\mochiOS\SDK"
    !endif
!macroend

Var Selection
!macro Sdk id title
    Section "${title}" sdk_${id}
        SetOutPath "$PLUGINSDIR\packages\${id}"
        File /r "packages\${id}\*"
    SectionEnd
!macroend
!include components.nsh
!macroundef Sdk

Function .onInit
    !insertmacro Init
    ${GetParameters} $0
    ClearErrors
    ${GetOptions} $0 "/SDK=" $Selection
    ${IfNot} ${Errors}
        StrCpy $Selection ",$Selection,"
        !macro Sdk id title
            ${StrStr} $1 $Selection ",${id},"
            ${If} $1 == ""
                !insertmacro UnselectSection ${sdk_${id}}
            ${EndIf}
        !macroend
        !include components.nsh
    ${EndIf}
FunctionEnd

!include count.nsh
Function CheckSelection
    StrCpy $0 0
    check:
        SectionGetFlags $0 $1
        IntOp $1 $1 & ${SF_SELECTED}
        IntCmp $1 0 next
        Return
    next:
        IntOp $0 $0 + 1
        IntCmp $0 ${SdkCount} empty check
    empty:
        MessageBox MB_ICONEXCLAMATION "$(Empty)"
        Abort
FunctionEnd

Function un.onInit
    !insertmacro Init
FunctionEnd

!macro Apply action
    SetOutPath "$PLUGINSDIR"
    File "store.exe"
    nsExec::ExecToStack '"$PLUGINSDIR\store.exe" ${action} "$INSTDIR"'
    Pop $0
    Pop $1
    ${If} $0 != 0
        DetailPrint "$1"
        MessageBox MB_ICONSTOP "$1" /SD IDOK
        SetErrorLevel 1
        Abort
    ${EndIf}
    !ifndef TEST
        SendMessage ${HWND_BROADCAST} ${WM_SETTINGCHANGE} 0 "STR:Environment" /TIMEOUT=3000
    !endif
!macroend

Section -Register
    SetOutPath "$PLUGINSDIR"
    File "catalog.txt"
    IfFileExists "$PLUGINSDIR\packages\*.*" selected
        MessageBox MB_ICONSTOP "$(Empty)" /SD IDOK
        SetErrorLevel 1
        Abort
    selected:
    !insertmacro Apply install
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    WriteRegStr ${Hive} "${Product}" "DisplayName" "mochiOS SDK"
    WriteRegStr ${Hive} "${Product}" "Publisher" "mochiOS"
    WriteRegStr ${Hive} "${Product}" "InstallLocation" "$INSTDIR"
    WriteRegStr ${Hive} "${Product}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD ${Hive} "${Product}" "NoModify" 1
    WriteRegDWORD ${Hive} "${Product}" "NoRepair" 1
SectionEnd

Section Uninstall
    !insertmacro Apply remove
    DeleteRegKey ${Hive} "${Product}"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd

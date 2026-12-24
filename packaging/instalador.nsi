; Instalador do Featherbox, por usuário e sem administrador. Gere por scripts\instalador.ps1.
;
;   Featherbox-Setup.exe            com perguntas
;   Featherbox-Setup.exe /PASSIVO   só o progresso; reabre o app no fim (é como o app se atualiza)
;   Featherbox-Setup.exe /S         sem janela e sem reabrir
;
; Códigos de saída: 0 certo; 2 erro; 3 app aberto; 4 sem espaço; 5 versão mais antiga;
; 6 a versão nova não abre neste computador.
;
; A raiz é %LOCALAPPDATA%\Programs\Featherbox. Os dados ficam em %LOCALAPPDATA%\Featherbox e nunca
; são tocados. A versão nova é extraída em "nova" e conferida antes de duas renomeações: "app" vira
; "anterior" e "nova" vira "app". Até a primeira delas, a versão em uso não muda em nada.
;
; Com /DTESTE=<id>, o registro, os atalhos e a pasta são outros: a raiz vem de /D= e a pasta de
; dados, do ambiente. Só essa forma tem as falhas provocadas (Ponto e Falha).

Unicode true
!ifndef VERSAO | PACOTE | SAIDA | TAMANHO_KB
  !error "Use scripts\instalador.ps1."
!endif

SetCompressor /SOLID lzma
SetCompressorDictSize 64
RequestExecutionLevel user
CRCCheck force
ManifestDPIAware true
ManifestSupportedOS Win10
AllowRootDirInstall false
BrandingText "Featherbox ${VERSAO}"
Name "Featherbox"
OutFile "${SAIDA}"
!ifdef TESTE
  InstallDir "" ; só vale a de /D=
!else
  InstallDir "$LOCALAPPDATA\Programs\Featherbox"
!endif

!include LogicLib.nsh
!include FileFunc.nsh
!include WordFunc.nsh
!include WinVer.nsh
!include x64.nsh
!include Util.nsh
!include Win\COM.nsh
!include MUI2.nsh

!define EXE "Featherbox.exe"
!define FOLGA_KB 204800 ; 200 MB
!ifdef TESTE
  !define CHAVE "Software\Featherbox-Teste-${TESTE}"
  !define MUTEX "Featherbox-Setup-${TESTE}"
  !define MENU "$INSTDIR\atalhos\menu"
  !define AREA "$INSTDIR\atalhos\area"
!else
  !define CHAVE "Software\Microsoft\Windows\CurrentVersion\Uninstall\Featherbox"
  !define MUTEX "Featherbox-Setup"
  !define MENU "$SMPROGRAMS"
  !define AREA "$DESKTOP"
!endif

VIProductVersion "${VERSAO}.0"
VIFileVersion "${VERSAO}.0"
VIAddVersionKey /LANG=1046 "ProductName" "Featherbox"
VIAddVersionKey /LANG=1046 "ProductVersion" "${VERSAO}"
VIAddVersionKey /LANG=1046 "FileVersion" "${VERSAO}"
VIAddVersionKey /LANG=1046 "FileDescription" "Instalador do Featherbox"
VIAddVersionKey /LANG=1046 "LegalCopyright" "© 2026 Jonas Augusto. Licença MIT."

Var Modo       ; manual, passivo ou silencioso
Var Dados      ; pasta dos dados, só para mostrar e abrir
Var Espera     ; segundos à espera de o app fechar, e prazo da conferência
Var Primeira   ; 1 se não havia app instalado
Var Trocando   ; 1 entre as duas renomeações
Var Codigo
Var Mensagem

; -- páginas -------------------------------------------------------------------
!define MUI_ICON "featherbox.ico"
!define MUI_UNICON "featherbox.ico"
!define MUI_ABORTWARNING

!define MUI_PAGE_CUSTOMFUNCTION_PRE SoManual
!define MUI_WELCOMEPAGE_TITLE "Instalar o Featherbox ${VERSAO}"
!define MUI_WELCOMEPAGE_TEXT "O Featherbox será instalado só para o seu usuário, sem pedir administrador.$\r$\n$\r$\nSe ele já estiver instalado, será atualizado. Seus dados não mudam.$\r$\n$\r$\nClique em Instalar para continuar."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_PAGE_CUSTOMFUNCTION_PRE SoManual
!define MUI_FINISHPAGE_TITLE "Featherbox ${VERSAO} instalado"
!define MUI_FINISHPAGE_TEXT "O atalho está no menu Iniciar."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o Featherbox"
!define MUI_FINISHPAGE_RUN_FUNCTION AbrirApp
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Featherbox desinstalado"
!define MUI_FINISHPAGE_TEXT "Seus dados continuam em:$\r$\n$Dados"
!define MUI_FINISHPAGE_LINK "Abrir a pasta dos dados"
!define MUI_FINISHPAGE_LINK_LOCATION "$Dados"
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "PortugueseBR"

; -- provas (só na compilação de TESTE) ------------------------------------------
!macro Ponto nome ; queda: o processo some aqui
  !ifdef TESTE
    Push $R9
    Push $R8
    StrCpy $R8 0
    ${If} ${Errors}
      StrCpy $R8 1
    ${EndIf}
    ReadEnvStr $R9 FEATHERBOX_TESTE_QUEDA ; sem a variável, marca erro
    ${If} $R9 == "${nome}"
      System::Call 'kernel32::TerminateProcess(p -1, i 99)'
    ${EndIf}
    ClearErrors
    ${If} $R8 = 1
      SetErrors
    ${EndIf}
    Pop $R8
    Pop $R9
  !endif
!macroend
!define Ponto "!insertmacro Ponto"

!macro Falha nome ; falha: a operação anterior conta como erro
  !ifdef TESTE
    Push $R9
    ${If} ${Errors}
      SetErrors
    ${Else}
      ReadEnvStr $R9 FEATHERBOX_TESTE_FALHA
      ClearErrors
      ${If} $R9 == "${nome}"
        SetErrors
      ${EndIf}
    ${EndIf}
    Pop $R9
  !endif
!macroend
!define Falha "!insertmacro Falha"

; -- partes comuns ao instalador e ao desinstalador --------------------------------
!macro Comuns un

; Pasta, limites e um instalador por vez.
Function ${un}Iniciar
  SetShellVarContext current
  StrCpy $Espera 120
  !ifdef TESTE
    ReadEnvStr $Dados LOCALAPPDATA
    StrLen $0 "$LOCALAPPDATA\Featherbox"
    StrCpy $0 $INSTDIR $0
    StrLen $1 "$LOCALAPPDATA\Programs"
    StrCpy $1 $INSTDIR $1
    ${If} $INSTDIR == ""
    ${OrIf} $Dados == ""
    ${OrIf} $Dados == $LOCALAPPDATA
    ${OrIf} $0 == "$LOCALAPPDATA\Featherbox"
    ${OrIf} $1 == "$LOCALAPPDATA\Programs"
      SetErrorLevel 2
      Quit
    ${EndIf}
    ReadEnvStr $0 FEATHERBOX_TESTE_ESPERA
    ${If} $0 != ""
      StrCpy $Espera $0
    ${EndIf}
  !else
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Featherbox"
    StrCpy $Dados "$LOCALAPPDATA"
  !endif
  StrCpy $Dados "$Dados\Featherbox"
  StrCpy $Mensagem ""

  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "${MUTEX}") p .r0 ?e'
  Pop $0
  ${If} $0 = 183 ; ERROR_ALREADY_EXISTS
    ${If} $Modo == "manual"
      MessageBox MB_OK|MB_ICONINFORMATION "O instalador do Featherbox já está aberto."
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}
FunctionEnd

; Uma pasta que é junção ou link levaria a apagar ou gravar em outro lugar. $0 = 1 se houver.
Function ${un}TemDesvio
  StrCpy $0 0
  Push "$INSTDIR"
  Push "$INSTDIR\app"
  Push "$INSTDIR\nova"
  Push "$INSTDIR\anterior"
  ${ForEach} $1 1 4 + 1
    Pop $2
    System::Call 'kernel32::GetFileAttributesW(w r2) i .r3'
    ${If} $3 <> -1
      IntOp $3 $3 & 0x400 ; FILE_ATTRIBUTE_REPARSE_POINT
      ${If} $3 <> 0
        StrCpy $0 1
      ${EndIf}
    ${EndIf}
  ${Next}
FunctionEnd

; Desliga as junções e os links de dentro da pasta no topo da pilha: o RMDir /r do NSIS entra neles e
; apagaria o que há do outro lado. $R7 = 1 se algum não saiu.
Function ${un}Desligar
  Exch $0
  Push $1
  Push $2
  Push $3
  FindFirst $1 $2 "$0\*.*"
  ${DoWhile} $2 != ""
    ${If} $2 != "."
    ${AndIf} $2 != ".."
    ${AndIf} ${FileExists} "$0\$2\*.*"
      System::Call 'kernel32::GetFileAttributesW(w "$0\$2") i .r3'
      IntOp $3 $3 & 0x400
      ${If} $3 = 0
        Push "$0\$2"
        Call ${un}Desligar
      ${Else}
        System::Call 'kernel32::RemoveDirectoryW(w "$0\$2") i .r3' ; só o link
        ${If} $3 = 0
          StrCpy $R7 1
        ${EndIf}
      ${EndIf}
    ${EndIf}
    FindNext $1 $2
  ${Loop}
  FindClose $1
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; Apaga a pasta no topo da pilha. Quem chama confere se ela saiu.
Function ${un}Apagar
  Exch $R6
  StrCpy $R7 0
  Push $R6
  Call ${un}Desligar
  ${If} $R7 = 0
    RMDir /r $R6
  ${EndIf}
  Pop $R6
  ClearErrors
FunctionEnd

; $0 = 1 se o programa está em uso: o Windows não deixa gravar num executável que está rodando.
Function ${un}EmUso
  StrCpy $0 0
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\app\${EXE}", i 0x40000000, i 7, p 0, i 3, i 0, p 0) p .r1 ?e'
  Pop $2
  ${If} $1 P<> -1
    System::Call 'kernel32::CloseHandle(p r1)'
  ${ElseIf} $2 = 32 ; ERROR_SHARING_VIOLATION
    StrCpy $0 1
  ${EndIf}
FunctionEnd

; Tira a pasta "app" do lugar, com o nome que está em $3. Espera o app fechar; nunca o encerra.
; $0 = 0 se conseguiu e 3 se o app continuou aberto.
Function ${un}TirarApp
  StrCpy $4 0
  ${Do}
    Call ${un}EmUso
    ${If} $0 = 0
      Push "$INSTDIR\$3"
      Call ${un}Apagar
      Rename "$INSTDIR\app" "$INSTDIR\$3"
      ${Falha} "primeira-troca"
      ${IfNot} ${Errors}
        StrCpy $0 0
        Return
      ${EndIf}
    ${EndIf}
    ${If} $Modo == "manual"
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "O Featherbox está aberto. Feche-o pelo ícone perto do relógio (botão direito, Sair) e clique em Repetir." IDRETRY +3
      StrCpy $0 3
      Return
    ${Else}
      DetailPrint "Esperando o Featherbox fechar..."
      IntOp $4 $4 + 1
      ${If} $4 > $Espera
        StrCpy $0 3
        Return
      ${EndIf}
      Sleep 1000
    ${EndIf}
  ${Loop}
FunctionEnd

!macroend
!insertmacro Comuns ""
!insertmacro Comuns "un."

; -- instalador ------------------------------------------------------------------
Function .onInit
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PASSIVO" $1
  ${IfNot} ${Errors}
    StrCpy $Modo "passivo"
  ${ElseIf} ${Silent}
    StrCpy $Modo "silencioso"
  ${Else}
    StrCpy $Modo "manual"
  ${EndIf}
  Call Iniciar
  ${IfNot} ${AtLeastWin10}
  ${OrIfNot} ${RunningX64}
    ${If} $Modo == "manual"
      MessageBox MB_OK|MB_ICONSTOP "O Featherbox precisa do Windows 10 ou 11 de 64 bits."
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}
FunctionEnd

Function SoManual
  ${If} $Modo != "manual"
    Abort
  ${EndIf}
FunctionEnd

Function AbrirApp
  SetOutPath $TEMP ; com a pasta corrente dentro da raiz, a próxima troca falharia
  Exec '"$INSTDIR\app\${EXE}"'
FunctionEnd

; Devolve a versão anterior, se a troca parou no meio, e apaga o que sobrou da nova.
Function Desfazer
  SetOutPath $TEMP
  ${If} $Trocando = 1
    ${ForEach} $5 1 20 + 1
      ClearErrors
      Rename "$INSTDIR\anterior" "$INSTDIR\app"
      ${IfNot} ${Errors}
        ${Break}
      ${EndIf}
      Sleep 250
    ${Next}
    StrCpy $Trocando 0
  ${EndIf}
  Push "$INSTDIR\nova"
  Call Apagar
  RMDir "$INSTDIR" ; só se estiver vazia
  ${If} $Modo == "passivo"
  ${AndIf} $Codigo <> 3
  ${AndIf} ${FileExists} "$INSTDIR\app\${EXE}"
    Call AbrirApp
  ${EndIf}
FunctionEnd

; Termina com $Codigo. Fora do modo manual, quem explica o erro é o app.
Function Falhar
  Call Desfazer
  ${If} $Modo == "manual"
  ${AndIf} $Mensagem != ""
    MessageBox MB_OK|MB_ICONEXCLAMATION "$Mensagem"
  ${EndIf}
  SetErrorLevel $Codigo
  Quit
FunctionEnd

!macro Falhar codigo mensagem
  StrCpy $Codigo ${codigo}
  StrCpy $Mensagem "${mensagem}"
  Call Falhar
!macroend
!define Falhar "!insertmacro Falhar"
!define SEM_MUDANCA "A versão que você usa não mudou."

; Erro fatal do próprio NSIS, como disco cheio no meio da gravação: não passa por Falhar.
Function .onInstFailed
  ${If} $Codigo != "" ; já tratado
    Return
  ${EndIf}
  StrCpy $Codigo 2
  Call Desfazer
  SetErrorLevel 2
FunctionEnd

; $0 = versão de instalado.json, ou vazio se não der para saber.
Function VersaoInstalada
  StrCpy $0 ""
  ClearErrors
  FileOpen $1 "$INSTDIR\instalado.json" r
  ${If} ${Errors}
    Return
  ${EndIf}
  FileRead $1 $2 200
  FileClose $1
  ${WordFind2X} $2 '"version": "' '"' "E+1" $3
  ${If} ${Errors}
    Return
  ${EndIf}
  ; Só números e pontos: com outra coisa, a comparação não faria sentido.
  ${WordFind} $3 "." "E#" $4
  ${If} ${Errors}
  ${OrIf} $4 <> 3
    Return
  ${EndIf}
  ${StrFilter} $3 "1" "." "" $4
  ${If} $4 == $3
    StrCpy $0 $3
  ${EndIf}
FunctionEnd

; $0 = KB livres no volume da pasta em $1 (no máximo 2 TB) e $2 = o volume.
Function Livre
  System::Call 'kernel32::GetVolumePathNameW(w r1, w .r2, i ${NSIS_MAX_STRLEN})'
  System::Call 'kernel32::GetDiskFreeSpaceExW(w r1, *l .r0, p 0, p 0) i .r3'
  ${If} $3 = 0
    StrCpy $0 0
    Return
  ${EndIf}
  System::Int64Op $0 / 1024
  Pop $0
  System::Int64Op $0 > 2147483647
  Pop $3
  ${If} $3 = 1
    StrCpy $0 2147483647
  ${EndIf}
FunctionEnd

; O NSIS descomprime tudo num arquivo em %TEMP% e só dali grava os arquivos: precisa caber duas
; vezes, uma em cada lugar, que costumam ser o mesmo disco.
Function ConferirEspaco
  IntOp $6 ${TAMANHO_KB} + ${FOLGA_KB}
  StrCpy $1 $INSTDIR
  Call Livre
  StrCpy $4 $0
  StrCpy $5 $2
  StrCpy $1 $TEMP
  Call Livre
  ${If} $2 == $5
    IntOp $6 $6 + ${TAMANHO_KB}
  ${EndIf}
  ${If} $4 < $6
  ${OrIf} $0 < $6
    IntOp $6 $6 / 1024
    ${Falhar} 4 "Falta espaço: são precisos $6 MB livres no disco para instalar. Libere espaço e tente de novo. ${SEM_MUDANCA}"
  ${EndIf}
FunctionEnd

; Garante que os arquivos da pasta no topo da pilha chegaram ao disco. Sem isto, uma queda de
; energia logo depois da troca poderia deixar arquivos vazios na versão nova.
Function GravarNoDisco
  Exch $0
  Push $1
  Push $2
  Push $3
  FindFirst $1 $2 "$0\*.*"
  ${DoWhile} $2 != ""
    ${If} $2 != "."
    ${AndIf} $2 != ".."
      ${If} ${FileExists} "$0\$2\*.*"
        Push "$0\$2"
        Call GravarNoDisco
      ${Else}
        System::Call 'kernel32::CreateFileW(w "$0\$2", i 0x40000000, i 7, p 0, i 3, i 0, p 0) p .r3'
        ${If} $3 P<> -1
          System::Call 'kernel32::FlushFileBuffers(p r3)'
          System::Call 'kernel32::CloseHandle(p r3)'
        ${EndIf}
      ${EndIf}
    ${EndIf}
    FindNext $1 $2
  ${Loop}
  FindClose $1
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; Troca o arquivo $1 pelo $0 de uma vez só. Marca erro se não der.
Function Substituir
  System::Call 'kernel32::MoveFileExW(w r0, w r1, i 9) i .r2' ; REPLACE_EXISTING, WRITE_THROUGH
  ClearErrors
  ${If} $2 = 0
    Delete $0
    SetErrors
  ${EndIf}
FunctionEnd

Section "Featherbox"
  StrCpy $Trocando 0
  StrCpy $Codigo ""
  SetOutPath $TEMP
  Call TemDesvio
  ${If} $0 = 1
    ; Nem limpar é seguro aqui: sai sem mexer em nada.
    StrCpy $Codigo 2
    ${If} $Modo == "manual"
      MessageBox MB_OK|MB_ICONSTOP "A pasta $INSTDIR, ou uma dentro dela, é um atalho para outro lugar. Nada foi alterado."
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}
  ClearErrors
  CreateDirectory $INSTDIR
  ${If} ${Errors}
    ${Falhar} 2 "Não foi possível criar a pasta $INSTDIR."
  ${EndIf}

  ; Uma queda entre as duas renomeações deixa só a anterior.
  ${IfNot} ${FileExists} "$INSTDIR\app\*.*"
  ${AndIf} ${FileExists} "$INSTDIR\anterior\*.*"
    ClearErrors
    Rename "$INSTDIR\anterior" "$INSTDIR\app"
    ${If} ${Errors}
      ${Falhar} 2 "Não foi possível devolver a versão anterior. Reinicie o computador e abra este instalador de novo."
    ${EndIf}
  ${EndIf}
  StrCpy $Primeira 1
  ${If} ${FileExists} "$INSTDIR\app\*.*"
    StrCpy $Primeira 0
    Call VersaoInstalada
    ${If} $0 != ""
      ${VersionCompare} "${VERSAO}" $0 $1
      ${If} $1 = 2
        ${If} $Modo != "manual"
          ${Falhar} 5 ""
        ${EndIf}
        MessageBox MB_YESNO|MB_ICONEXCLAMATION|MB_DEFBUTTON2 "Você já tem a versão $0, mais nova que esta (${VERSAO}). Voltar pode impedir o Featherbox de abrir os seus dados. Instalar mesmo assim?" IDYES +4
        ${Falhar} 5 ""
      ${EndIf}
    ${EndIf}
  ${EndIf}

  Push "$INSTDIR\nova"
  Call Apagar
  ${If} ${FileExists} "$INSTDIR\nova\*.*"
    ${Falhar} 2 "Não foi possível limpar uma instalação anterior. Reinicie o computador e tente de novo. ${SEM_MUDANCA}"
  ${EndIf}
  Call ConferirEspaco

  ; -- extração. O sinal de erro só é lido no fim: vale para qualquer arquivo.
  SetOverwrite try
  ClearErrors
  SetOutPath "$INSTDIR\nova"
  !ifdef TESTE
    File "${PACOTE}\${EXE}" ; a queda provocada deixa a pasta pela metade
    ${Ponto} "extracao"
  !endif
  File /r "${PACOTE}\*.*"
  ${Falha} "extracao"
  ${If} ${Errors}
    ${Falhar} 2 "Não foi possível gravar os arquivos da versão nova. ${SEM_MUDANCA}"
  ${EndIf}
  !ifdef TESTE
    ReadEnvStr $0 FEATHERBOX_TESTE_FALHA
    ${If} $0 == "fatal"
      Abort
    ${EndIf}
  !endif
  SetOutPath $TEMP

  ; As chaves de quem usa um .env ao lado do programa.
  ${If} ${FileExists} "$INSTDIR\app\.env"
    System::Call 'kernel32::CopyFileW(w "$INSTDIR\app\.env", w "$INSTDIR\nova\.env", i 0) i .r0'
    ${If} $0 = 0
      ${Falhar} 2 "Não foi possível copiar o arquivo .env. ${SEM_MUDANCA}"
    ${EndIf}
  ${EndIf}
  Push "$INSTDIR\nova"
  Call GravarNoDisco

  DetailPrint "Conferindo a versão nova..."
  ${Ponto} "conferencia"
  System::Call 'kernel32::SetErrorMode(i 0x8003)' ; um programa que quebra não abre caixa de erro
  IntOp $1 $Espera * 1000
  nsExec::Exec /TIMEOUT=$1 '"$INSTDIR\nova\${EXE}" --conferir-instalacao'
  Pop $0
  System::Call 'kernel32::SetErrorMode(i 0)'
  ${If} $0 != "0"
    ${Falhar} 6 "A versão ${VERSAO} não abre neste computador. ${SEM_MUDANCA}"
  ${EndIf}
  ${Ponto} "antes-da-troca"

  ; -- troca
  ${If} $Primeira = 0
    StrCpy $3 "anterior"
    Call TirarApp
    ${If} $0 <> 0
      ${Falhar} 3 "O Featherbox continua aberto. ${SEM_MUDANCA}"
    ${EndIf}
    StrCpy $Trocando 1
  ${EndIf}
  ${Ponto} "entre-as-trocas"
  ; O antivírus pode estar lendo a pasta que acabou de ser gravada.
  StrCpy $6 0
  ${ForEach} $5 1 20 + 1
    ClearErrors
    Rename "$INSTDIR\nova" "$INSTDIR\app"
    ${IfNot} ${Errors}
      StrCpy $6 1
      ${Break}
    ${EndIf}
    Sleep 250
  ${Next}
  ${If} $6 = 0
    ${Falhar} 2 "Não foi possível trocar a versão. ${SEM_MUDANCA}"
  ${EndIf}
  ${Ponto} "depois-da-troca"

  ClearErrors
  FileOpen $2 "$INSTDIR\instalado.novo" w
  FileWrite $2 '{"format": 1, "version": "${VERSAO}"}$\n'
  FileClose $2
  ${Falha} "registro"
  ${IfNot} ${Errors}
    StrCpy $0 "$INSTDIR\instalado.novo"
    StrCpy $1 "$INSTDIR\instalado.json"
    Call Substituir
  ${Else}
    SetErrors
  ${EndIf}
  ${If} ${Errors}
    Delete "$INSTDIR\instalado.novo"
    Rename "$INSTDIR\app" "$INSTDIR\nova"
    ${Falhar} 2 "Não foi possível terminar a instalação. ${SEM_MUDANCA}"
  ${EndIf}
  StrCpy $Trocando 0
  ${Ponto} "antes-dos-atalhos"

  ; -- daqui em diante a versão nova já vale: um erro não a desfaz.
  WriteUninstaller "$INSTDIR\Desinstalar.novo"
  StrCpy $0 "$INSTDIR\Desinstalar.novo"
  StrCpy $1 "$INSTDIR\Desinstalar.exe"
  Call Substituir
  WriteRegStr HKCU "${CHAVE}" "DisplayName" "Featherbox"
  WriteRegStr HKCU "${CHAVE}" "DisplayVersion" "${VERSAO}"
  WriteRegStr HKCU "${CHAVE}" "Publisher" "Jonas Augusto"
  WriteRegStr HKCU "${CHAVE}" "DisplayIcon" "$INSTDIR\app\${EXE}"
  WriteRegStr HKCU "${CHAVE}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${CHAVE}" "URLInfoAbout" "https://github.com/JonasaAugusto/multitool"
  WriteRegStr HKCU "${CHAVE}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegStr HKCU "${CHAVE}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
  WriteRegDWORD HKCU "${CHAVE}" "EstimatedSize" ${TAMANHO_KB}
  WriteRegDWORD HKCU "${CHAVE}" "NoModify" 1
  WriteRegDWORD HKCU "${CHAVE}" "NoRepair" 1

  CreateDirectory "${MENU}"
  CreateShortcut "${MENU}\Featherbox.lnk" "$INSTDIR\app\${EXE}"
  ${If} $Primeira = 1 ; quem apagou o da Área de Trabalho não o recebe de volta
    CreateDirectory "${AREA}"
    CreateShortcut "${AREA}\Featherbox.lnk" "$INSTDIR\app\${EXE}"
  ${EndIf}
  SetErrorLevel 0
  ${If} $Modo == "passivo"
    Call AbrirApp
  ${EndIf}
SectionEnd

; -- desinstalador ---------------------------------------------------------------
Function un.onInit
  ${If} ${Silent}
    StrCpy $Modo "silencioso"
  ${Else}
    StrCpy $Modo "manual"
  ${EndIf}
  Call un.Iniciar
FunctionEnd

; $0 = 1 se o atalho em $1 abre o programa instalado. Um atalho para outra cópia não é nosso.
Function un.AtalhoNosso
  StrCpy $0 0
  StrCpy $4 ""
  !insertmacro ComHlpr_CreateInProcInstance ${CLSID_ShellLink} ${IID_IShellLink} r2 ""
  ${If} $2 P<> 0
    ${IUnknown::QueryInterface} $2 '("${IID_IPersistFile}",.r3)'
    ${If} $3 P<> 0
      ${IPersistFile::Load} $3 '(r1,0)'
      ${IShellLink::GetPath} $2 '(.r4,${NSIS_MAX_STRLEN},0,0)'
      ${IUnknown::Release} $3 ""
    ${EndIf}
    ${IUnknown::Release} $2 ""
  ${EndIf}
  ${If} $4 == "$INSTDIR\app\${EXE}"
    StrCpy $0 1
  ${EndIf}
FunctionEnd

!macro ApagarAtalho arquivo
  StrCpy $1 "${arquivo}"
  Call un.AtalhoNosso
  ${If} $0 = 1
    Delete "${arquivo}"
  ${EndIf}
!macroend

Section "un.Featherbox"
  SetOutPath $TEMP
  Call un.TemDesvio
  ${If} $0 = 1
    ${If} $Modo == "manual"
      MessageBox MB_OK|MB_ICONSTOP "A pasta $INSTDIR, ou uma dentro dela, é um atalho para outro lugar. Nada foi apagado."
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}

  ; Renomear antes de apagar garante que nada está em uso.
  ${If} ${FileExists} "$INSTDIR\app\*.*"
    StrCpy $3 "nova"
    Call un.TirarApp
    ${If} $0 <> 0
      SetErrorLevel 3
      Quit
    ${EndIf}
  ${EndIf}
  Push "$INSTDIR\nova"
  Call un.Apagar
  Push "$INSTDIR\anterior"
  Call un.Apagar
  ${If} ${FileExists} "$INSTDIR\nova\*.*"
  ${OrIf} ${FileExists} "$INSTDIR\anterior\*.*"
    ${If} $Modo == "manual"
      MessageBox MB_OK|MB_ICONEXCLAMATION "Alguns arquivos estão em uso. Reinicie o computador e desinstale de novo."
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}

  !insertmacro ApagarAtalho "${MENU}\Featherbox.lnk"
  !insertmacro ApagarAtalho "${AREA}\Featherbox.lnk"
  !ifdef TESTE
    RMDir "${MENU}"
    RMDir "${AREA}"
    RMDir "$INSTDIR\atalhos"
  !endif
  Delete "$INSTDIR\instalado.json"
  Delete "$INSTDIR\instalado.novo"
  Delete "$INSTDIR\Desinstalar.novo"
  DeleteRegKey HKCU "${CHAVE}"
  Delete "$INSTDIR\Desinstalar.exe"
  RMDir "$INSTDIR" ; sem /r: o que não é nosso fica
  SetErrorLevel 0
SectionEnd

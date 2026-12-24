"""Comandos com < e >, escritos antes de a regra das lacunas rodar. São só textos: nada executa."""

# Comandos que a pessoa pode já ter salvo: nenhum pode ser bloqueado.
LEGITIMATE = [
    ("cmd", "sort <entrada.txt >saida.txt"),
    ("cmd", "sort <ENTRADA> SAIDA.TXT"),
    ("cmd", "more < LEIAME"),
    ("cmd", "mysql -u ana vendas <BACKUP.SQL"),
    ("cmd", "dir /b >LISTA 2>&1"),
    ("cmd", "echo ^<TITULO^> > pagina.html"),
    ("cmd", "echo ^<HTML^>^<BODY^>^</BODY^>^</HTML^> > a.html"),
    ("cmd", "for /f %i in ('type ^<LISTA') do echo %i"),
    ("powershell", "[xml]$x = '<CONFIG><PORTA>80</PORTA></CONFIG>'"),
    ("powershell", "Set-Content a.html '<BR><HR><P>oi</P>'"),
    ("powershell", "$h = @'\n<HTML>\n<BODY>oi</BODY>\n</HTML>\n'@\n$h | Set-Content a.html"),
    ("powershell", "Select-String -Path *.xml -Pattern '<NOME>'"),
    ("powershell", "(Get-Content a.xml) -replace '<VERSAO>.*</VERSAO>', '<VERSAO>2</VERSAO>'"),
    ("powershell", "$l = New-Object 'System.Collections.Generic.List[string]'; $l.Count > n.txt"),
    ("powershell", "[regex]::Match($t, '(?<ANO>\\d{4})').Groups['ANO'].Value"),
    ("powershell", "Get-Process 2>$null >lista.txt"),
    ("powershell", 'bash -c "cat <<EOF\n<TAG>\nEOF"'),
    ("powershell", "if ($a -lt 3) { 'A <B> C' }"),
    ("powershell", "git log --format='%an <%ae>'"),
    ("powershell", "Send-MailMessage -From 'Ana <ana@exemplo.com>' -To $x"),
]

# (terminal, comando como a IA o escreve, lacunas declaradas por ela, quantas são)
WITH_BLANKS = [
    ("powershell", "Get-ChildItem <PASTA> -Recurse", ["<PASTA>"], 1),
    ("powershell", 'Get-ChildItem "<PASTA>\\*.log"', [], 1),
    ("powershell", "Copy-Item '<ORIGEM>' '<DESTINO>'", ["<ORIGEM>", "<DESTINO>"], 2),
    ("powershell", "Stop-Service -Name <nome do serviço> -WhatIf", ["<nome do serviço>"], 1),
    ("powershell", "Test-NetConnection <ENDEREÇO> -Port <PORTA>", ["<ENDEREÇO>"], 2),
    ("cmd", "findstr <TEXTO> arquivo.txt", ["<TEXTO>"], 1),
    ("cmd", "copy <ORIGEM> <DESTINO>", [], 2),
    ("cmd", 'ren "<NOME ATUAL>" "<NOME_NOVO>"', [], 2),
    ("cmd", "ping <SERVIDOR> > saida.txt", ["<SERVIDOR>"], 1),
    ("powershell", "Set-Content a.xml '<PORTA><NUMERO></PORTA>'", ["<NUMERO>"], 1),
]

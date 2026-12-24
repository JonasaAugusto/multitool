"""Senha em opção de comando: o que é achado, com senhas inventadas e nenhum comando executado."""

import time

import pytest

from .. import masking
from .masking_cases import WITH_SECRET, WITHOUT_SECRET

SECRET = "Zebra" + "7q"

# Aqui a palavra depois da opção é o nome do banco, mas o mesmo texto serviria para uma senha.
IN_DOUBT = 'mysql -h db -P 3307 -u root --password vendas -e "select 1"'


def _visible(shell, command):
    """O comando com "#" no lugar do que é achado."""
    pieces, last = [], 0
    for start, end, kind in masking.all_secrets(shell, command):
        assert kind and start < end
        pieces += (command[last:start], "#")
        last = end
    return "".join((*pieces, command[last:]))


@pytest.mark.parametrize("shell,command,secret", WITH_SECRET)
def test_the_password_is_found(shell, command, secret):
    seen = _visible(shell, command.replace("@@", secret, 1))
    assert "#" in seen and secret not in seen


@pytest.mark.parametrize("shell,command", WITHOUT_SECRET)
def test_a_command_without_password_stays_readable(shell, command):
    if command == IN_DOUBT:
        assert _visible(shell, command) == command.replace("vendas", "#")
    else:
        assert _visible(shell, command) == command


# Escritos depois da primeira medição, para procurar furos. "#" é onde fica a senha.
HARD = {
    "cmd": """curl -u#: https://x.com
curl https://x.com?a=1&b=2 -u#
curl -H "X-Api-Key: #" https://x.com
curl -d "user=ana&senha=#&x=1" https://x.com
curl --cert C:\\c.pem:# https://x.com
dir&mysql -p#
mysql -vp# db
mysqladmin -u root password #
set "PGPASSWORD=#"
net use z: "\\\\srv\\minha pasta" #
net user "Ana Maria" # /add
echo #|runas /user:ana cmd
CMDKEY.EXE /ADD:srv /USER:ana /PASS:#
runas /user:ana /password:# cmd
docker --config c login -u ana -p #
sqlcmd -S srv -Usa -P"#"
"C:\\Program Files\\7-Zip\\7z.exe" x a.7z -p#
schtasks /create /tn x /RP "#" /ru ana
setx /s srv SENHA_DB #
sqlplus ana/#@db
netsh wlan set profileparameter name=x keyMaterial=#
wsl bash -c "sshpass -p '#' ssh a@b"
redis-cli -u redis://:#@h:6379
python app.py --senha #""",
    "powershell": """$senha = '#'
${env:SENHA}="#"
$env:TOKEN_GITHUB="#"
Set-Item env:SENHA "#"
[Environment]::SetEnvironmentVariable("SENHA","#","User")
New-Object System.Net.NetworkCredential("ana","#")
"#" | ConvertTo-SecureString -AsPlainText -Force
Invoke-RestMethod x -Headers @{Authorization="Basic #"}
Start-Process mysql -ArgumentList "-uroot","-p#"
Start-Process mysql -ArgumentList '-uroot -p# db'
$p = "Server=x;Uid=a;Pwd=#;"
export SENHA=#
echo "#" | sudo -S ls""",
}


@pytest.mark.parametrize(
    "shell,shape", [(shell, line) for shell, text in HARD.items() for line in text.splitlines()]
)
def test_other_ways_to_write_the_password(shell, shape):
    seen = _visible(shell, shape.replace("#", SECRET))
    assert "#" in seen and SECRET not in seen


def test_a_value_with_spaces_or_escapes_is_found_whole():
    assert _visible("cmd", "set SENHA=minha senha longa&& dir") == "set SENHA=#&& dir"
    assert _visible("cmd", "mysql -pa^&b^|c vendas") == "mysql -p# vendas"
    assert _visible("powershell", "mysql -p'it''s; x' vendas") == "mysql -p'#' vendas"


def test_the_same_password_is_found_elsewhere():
    assert SECRET not in _visible("cmd", f"mysql -p{SECRET} db\nrem era {SECRET}")


@pytest.mark.parametrize(
    "piece",
    ['"', "(", "-p", "$", "://a:", "&", "^\n", '\\"', "curl -u ", "set senha=", "'a':'", "\"a 'b "],
)
def test_hostile_text_is_fast(piece):
    text = (piece * 8000)[:8000]
    start = time.perf_counter()
    for shell in ("cmd", "powershell"):
        masking.command_secrets(shell, text)
    assert time.perf_counter() - start < 3

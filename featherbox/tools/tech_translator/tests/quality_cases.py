"""Listas escritas antes de rodar as regras, para medir alarmes. Não ajuste para o teste passar."""

# (original, tradução correta). A ordem muda em algumas porque a outra língua pede.
RIGHT = [
    ("Copie `a.txt` para `b.txt` antes de sair.", "Copy `a.txt` to `b.txt` before leaving."),
    ("O arquivo `rotas.py` do módulo `api` mudou.", "The `api` module's `rotas.py` file changed."),
    ("Use `git add` e depois `git commit`.", "Use `git add` and then `git commit`."),
    ("De 10 a 20 pedidos por minuto.", "From 10 to 20 orders per minute."),
    ("O limite passou de 5 para 8 em 2024.", "In 2024, the limit went from 5 to 8."),
    ("Rode `npm test` depois de `npm install`.", "After `npm install`, run `npm test`."),
    ("Troque {nome} por {email} no modelo.", "Replace {nome} with {email} in the template."),
    ("A função `soma` chama `valida`.", "The `soma` function calls `valida`."),
    ("`valida` é chamada por `soma`.", "`valida` is called by `soma`."),
    ("Veja https://a.com/x e https://b.com/y.", "See https://a.com/x and https://b.com/y."),
    ("A versão 3 saiu 2 anos depois da 1.", "Version 3 came out 2 years after 1."),
    ("São 3 filas com 50 itens cada.", "There are 3 queues with 50 items each."),
    ("Em 15 dias, 40 clientes migraram.", "40 customers migrated in 15 days."),
    (
        "O campo `id` da tabela `pedidos` é único.",
        "The `id` field of the `pedidos` table is unique.",
    ),
    (
        "O valor de `TEMPO_MAX` em `config.yaml` é 30.",
        "The `TEMPO_MAX` value in `config.yaml` is 30.",
    ),
    ("Se `x` for maior que `y`, pare.", "Stop if `x` is greater than `y`."),
    ("Defina `HOST` e `PORTA` no servidor.", "Set `HOST` and `PORTA` on the server."),
    ("O erro 404 aparece 2 vezes no log.", "Error 404 shows up 2 times in the log."),
    ("Dos 100 testes, 7 falharam.", "Out of 100 tests, 7 failed."),
    ("7 dos 100 testes falharam.", "7 of the 100 tests failed."),
    (
        "The `save` method of the `Order` class is slow.",
        "O método `save` da classe `Order` é lento.",
    ),
    ("The `Order` class's `save` method is slow.", "O método `save` da classe `Order` é lento."),
    ("Move `src/a.py` into `src/lib/`.", "Mova `src/a.py` para `src/lib/`."),
    ("Set `--porta` to `8080` first.", "Primeiro, defina `--porta` como `8080`."),
    ("It takes 5 minutes for 200 files.", "Leva 5 minutos para 200 arquivos."),
    ("For 200 files, it takes 5 minutes.", "Para 200 arquivos, leva 5 minutos."),
    ("Before `deploy`, run `build` and `lint`.", "Antes de `deploy`, rode `build` e `lint`."),
    ("The default is 30 seconds, up from 10.", "O padrão é 30 segundos; antes era 10."),
    ("Page 4 of 12, 25 rows per page.", "Página 4 de 12, 25 linhas por página."),
    ("`GET` returns 200 and `POST` returns 201.", "`GET` devolve 200 e `POST` devolve 201."),
]

# (original, tradução com dois trechos ou números trocados: o sentido muda).
WRONG = [
    ("Copie `a.txt` para `b.txt`.", "Copy `b.txt` to `a.txt`."),
    ("O limite subiu de 5 para 8.", "The limit went up from 8 to 5."),
    ("Rode `build` antes de `deploy`.", "Run `deploy` before `build`."),
    ("Troque {antigo} por {novo}.", "Replace {novo} with {antigo}."),
    ("São 3 filas com 50 itens cada.", "There are 50 queues with 3 items each."),
    (
        "O teste fica em https://a.com/t e a produção em https://b.com/p.",
        "Testing is at https://b.com/p and production at https://a.com/t.",
    ),
    ("Se `x` for maior que `y`, pare.", "If `y` is greater than `x`, stop."),
    ("`GET` devolve 200 e `POST` devolve 201.", "`GET` returns 201 and `POST` returns 200."),
    ("Espere 10 segundos e tente 3 vezes.", "Wait 3 seconds and try 10 times."),
    ("Set `HOST` to `localhost`.", "Defina `localhost` como `HOST`."),
    ("Merge `dev` into `main`.", "Junte a `main` na `dev`."),
    ("Page 4 of 12.", "Página 12 de 4."),
    ("Out of 100 tests, 7 failed.", "De 7 testes, 100 falharam."),
    ("Rename `src/a.py` to `src/b.py`.", "Renomeie `src/b.py` para `src/a.py`."),
    (
        "Escreva para ana@exemplo.com, com cópia para bia@exemplo.com.",
        "Write to bia@exemplo.com, copying ana@exemplo.com.",
    ),
]

CODE = """x = 1
nome = "Ana"
def soma(a, b):
class Pedido(Base):
class Pedido:
import os
from datetime import date
import React from 'react';
const total = 10;
let itens = [];
var x = y + 1;
function abrir(porta) {
if (a > b) {
} else {
for item in fila.itens():
if total == 0:
    return total
print("pronto")
abrir_fila(10, 20)
console.log(erro);
int main() {
#include <stdio.h>
git push origin main
$ ls -la
npm install express
pip install requests
docker run -p 80:80 nginx
SELECT nome FROM clientes WHERE id = 3
INSERT INTO pedidos VALUES (1, 2)
UPDATE clientes SET nome = 'Ana'
cd projetos/app
public static void main(String[] args) {
total += 1
self.fila.append(item)
while (true) {
for (int i = 0; i < 10; i++) {
.botao { color: red; }
echo "pronto"
pedidos.map(p => p.id)
try:""".split("\n")

PROSE = """O serviço grava o pedido na fila.
- enviar o pedido (opcional);
- revisar o contrato;
Fila = lugar onde os pedidos esperam.
Let me know if it works (or not).
If you want to change the limit:
For more details, see the guide:
Import the data before you start.
import taxes are high this year
from now on, we import everything
Return to the main page.
Select one item from the list.
Make sure the server is running.
Go to the settings page.
Git is a version control system.
Docker precisa estar instalado.
Classe A: clientes antigos;
O total é 10 (dez) itens.
Pedido(s) em atraso
Escolha uma opção: sim ou não
1. Abra o terminal.
# Como instalar
## Passo 2: configurar
| Nome | Valor |
> Atenção: isso apaga tudo.
Preço: R$ 10,00 (à vista)
Try again in 5 minutes.
While the job runs, wait.
Echo is the name of the project.
A => B quer dizer que A leva a B.
Use a tecla Ctrl+C para sair;
Ana (gerente): concordo.
Update the customers table first.
Olá, tudo bem? {risos}
for example, in Brazil:
Delete from the list what you do not need.
Nome: Ana; idade: 30;
Print the report (two copies).
var e bar são nomes comuns
class starts at 10:""".split("\n")

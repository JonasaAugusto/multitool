# Publicar uma versão

A versão é montada, assinada e publicada pelo GitHub, em **Actions > Publicar versão**
([release.yml](../.github/workflows/release.yml)). Nada é enviado à mão. Quem tem o Featherbox instalado recebe a
versão assim que ela é publicada.

## Uma vez só

1. Em **Settings > Environments**, crie o ambiente `release`. Em *Deployment branches and tags*, escolha
   *Selected branches and tags* e inclua só a branch `main`.
2. Crie as chaves no computador de quem publica:

   ```powershell
   .\.venv\Scripts\python.exe scripts\assinar.py gerar --enviar-github
   ```

   As duas chaves ficam em `Featherbox-chaves`, na pasta do usuário, cifradas para ele. Só a principal vai para o
   GitHub, no ambiente `release`, com o nome `FEATHERBOX_SIGNING_KEY`. A reserva nunca vai.
3. Copie as duas chaves **públicas** que o comando mostra para `PUBLIC_KEYS`, em `featherbox/core/update_source.py`.
4. Faça a cópia das chaves e guarde-a fora do computador, longe da senha:

   ```powershell
   .\.venv\Scripts\python.exe scripts\assinar.py copia --saida E:\featherbox-chaves.pem
   ```

   Sem essa cópia, perder o computador é perder a chave reserva.

## Cada versão

1. Aumente o número em `featherbox/__init__.py` e em `pyproject.toml`. Os dois precisam ser iguais.
2. Escreva `docs/NOTAS-<versão>.md`. Entre o título e a primeira seção vão de 1 a 4 linhas, com até 280 letras: é o que
   aparece no aviso dentro do app.
3. Junte à `main` e espere a CI dela ficar verde.
4. Em **Actions > Publicar versão > Run workflow**, escolha a `main` e escreva a tag, como `v0.3.0`. Não crie a tag
   antes: ela nasce com a publicação. Pelo terminal: `gh workflow run release.yml --ref main -f tag=v0.3.0`.
5. No fim, confira na página da versão:
   - não é rascunho e está marcada como *Latest*;
   - tem `Featherbox-Setup.exe`, `latest.json`, `SHA256SUMS.txt` e sete arquivos de código-fonte;
   - o instalador baixado passa em:

     ```powershell
     .\.venv\Scripts\python.exe scripts\assinar.py conferir --latest latest.json --instalador Featherbox-Setup.exe
     ```

## O que o workflow garante

- **Montar** não recebe a chave nem pode gravar no repositório. Ele recusa: outra branch, versão diferente da do código,
  versão que não seja maior que as publicadas, CI que não passou, `PUBLIC_KEYS` sem as duas chaves, notas fora do
  formato e biblioteca LGPL sem código-fonte. Depois roda o autoteste no programa montado e instala, atualiza por cima
  e desinstala, conferindo que os dados não mudam.
- **Publicar** só instala três pacotes, com hash, e só o passo que assina vê a chave. A versão sobe como rascunho, cada
  arquivo é baixado de volta e comparado, e só então ela aparece.

## Quando algo dá errado

| Situação | O que fazer |
|---|---|
| Falhou antes de publicar | Nada mudou para quem usa, e o rascunho criado é apagado. Corrija a causa, espere a CI e dispare de novo com a mesma tag |
| "Já existe uma release ou um rascunho" | O trabalho anterior foi interrompido. Confira que é um rascunho e apague-o na página de releases |
| "Os endereços públicos não responderam" | A versão foi publicada. Confira os dois links à mão antes de qualquer outra coisa |
| "A release voltou a ser rascunho" | A versão anterior continua valendo. A tag já existe: publique com um número maior |
| Versão publicada com defeito | Publique outra com número **maior**. O app nunca volta de versão sozinho. Nunca troque os arquivos de uma release: a assinatura deixa de conferir |

## Chave perdida ou vazada

As cópias já instaladas aceitam as chaves que estavam em `PUBLIC_KEYS` quando foram montadas. Por isso a versão que troca
as chaves precisa ser assinada por uma que elas já aceitem: **a reserva vira a principal**, e nasce uma reserva nova.

Principal perdida ou vazada:

1. Se vazou, apague já o segredo `FEATHERBOX_SIGNING_KEY` do ambiente `release` e troque a senha e os acessos da conta do
   GitHub. Quem tem a chave ainda precisa publicar neste repositório para atingir alguém.
2. Crie um par em outra pasta e ponha nela a reserva antiga como principal:

   ```powershell
   $antiga = "$HOME\Featherbox-chaves"; $nova = "$HOME\Featherbox-chaves-2"
   .\.venv\Scripts\python.exe scripts\assinar.py gerar --pasta $nova
   Copy-Item "$antiga\reserva.dpapi" "$nova\principal.dpapi" -Force
   .\.venv\Scripts\python.exe scripts\assinar.py gerar --pasta $nova --enviar-github
   ```

   O último comando não cria nada: mostra as duas públicas e envia a principal, que agora é a reserva antiga.
3. Troque as duas de `PUBLIC_KEYS` por essas, publique uma versão com número maior e faça uma cópia nova
   (`assinar.py copia --pasta $nova`).

Sem o cofre local, a reserva só existe na cópia guardada fora do computador; não há comando para trazê-la de volta, é
preciso abrir o PEM com a senha.

Perdidas as duas, não há como atualizar quem já instalou. Gere chaves novas e publique; cada pessoa baixa e instala uma vez à
mão, e os dados são mantidos.

## Código-fonte das bibliotecas LGPL

O programa leva o Qt e o Qt for Python (LGPL-3.0) e a GEOS (LGPL-2.1). O código-fonte exato vai como arquivo da própria
versão, cerca de 93 MB, em vez de só um link: a LGPL-2.1 pede o acesso no mesmo lugar do programa, e assim nada depende
de outro site continuar no ar. Não apague esses arquivos de uma versão que ainda ofereça o instalador.

Ao atualizar o PySide6 ou o shapely, `scripts/fontes.py` recusa a montagem até que os endereços e os hashes sejam
trocados.

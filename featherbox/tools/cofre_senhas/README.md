# Cofre de senhas (`cofre_senhas`)

Guarda senhas cifradas com uma senha-mestra que só a pessoa sabe. Lista com busca, gerador, cópia
fora do histórico do Windows e bloqueio automático. Não usa rede nem IA.

> **Se esquecer a senha-mestra, ninguém recupera estas senhas: nem o Featherbox, nem o backup.**
> Não existe pergunta secreta, chave reserva nem "esqueci a senha".

- **Dependência:** `cryptography` (Apache-2.0 ou BSD).
- **Entrada:** título, usuário, senha, endereço e notas.
- **Saída (`output_type`):** `texto` (cópia; não gera arquivo).
- **Parâmetros pré-configuráveis:** nenhum, para a busca inteligente não tocar no cofre.

## Quando o cofre se bloqueia

| Situação | Quando |
|---|---|
| Sem tecla nem clique no cofre | no prazo escolhido: 1, 2, 5, 10, 15 ou 30 minutos (padrão: 5) |
| Trocar de ferramenta ou sair da tela | na hora |
| Ocultar a janela | na hora; minimizar não conta, e vale o prazo |
| Windows bloqueado (Win+L) | em até 2 segundos |
| Computador suspenso | ao acordar, se o prazo venceu |
| Backup restaurado, janela fechada | na hora |

Bloquear fecha as janelas abertas e esvazia lista, campos e mensagens. Uma edição não salva se perde;
no caso do prazo, a tela avisa 30 segundos antes. Se uma gravação estiver em andamento, a tela se
bloqueia sem esperar, a gravação termina e um aviso diz se deu certo.

A senha copiada é apagada da área de transferência em cerca de 20 segundos, mesmo com o cofre já
bloqueado, para dar tempo de colar, e na hora ao encerrar. Use o botão **Copiar senha**: com a senha
visível, Ctrl+C faz uma cópia comum, que entra no histórico e não é apagada. Se o programa for encerrado
à força nesses 20 segundos, a cópia fica lá.

## O que ele protege e o que não protege

Protege o conteúdo, inclusive os títulos, de quem copiar o banco, o arquivo JSON ou um backup. Nem a
senha de recuperação do backup mostra os itens.

Não protege de:

- **programa malicioso com o cofre aberto:** ele pode ler a memória, a tela, o teclado e a área de
  transferência. O Python também não garante apagar da memória as cópias da senha e dos textos;
- **senha-mestra fraca:** quem tiver uma cópia pode tentar adivinhar quantas quiser;
- **item apagado ou versão antiga devolvida** por quem altera o banco ou o arquivo: o formato 1 não
  percebe. Conteúdo alterado ou trocado de lugar é recusado;
- **backups antigos:** abrem com a senha-mestra da época e ainda têm os itens excluídos depois.
  Restaurar um deles traz de volta a senha-mestra daquele dia.

Quem lê os dados cifrados ainda vê quantos itens há, o tamanho aproximado de cada um e o prazo de
bloqueio.

## Formato 1

O armazenamento é um `DataStore` do kit: a chave `cofre`, com o cabeçalho, e a coleção `registros`,
com um registro por item. Binários vão em Base64 comum, só na forma canônica. Campo a mais, a menos ou
fora dos limites é recusado.

| Campo do cabeçalho | Conteúdo |
|---|---|
| `formato` | `"featherbox-cofre"` |
| `versao` | `1` |
| `id` | id do cofre, 32 dígitos hexadecimais |
| `kdf.nome` | `"argon2id"` |
| `kdf.memoria_kib` | memória, em KiB: 262144; aceita de 65536 a 1048576 |
| `kdf.iteracoes` | passagens: 3; aceita de 3 a 10 |
| `kdf.vias` | vias: 4; aceita de 1 a 16 |
| `kdf.sal` | 16 bytes aleatórios, novos a cada troca de senha; aceita de 16 a 64 |
| `chave.nonce` | 12 bytes aleatórios |
| `chave.dados` | a chave dos registros (32 bytes) cifrada, mais 16 bytes de autenticação |

| Campo do registro | Conteúdo |
|---|---|
| `v` | `1` |
| `n` | 12 bytes aleatórios, novos a cada gravação |
| `c` | o item cifrado, mais 16 bytes de autenticação |

1. A senha-mestra, em Unicode NFC e UTF-8, passa pelo Argon2id e vira uma chave de 32 bytes.
2. Essa chave cifra outra, aleatória, com ChaCha20-Poly1305. O dado associado é a lista JSON compacta
   `[formato, versao, id, kdf.nome, memoria_kib, iteracoes, vias, sal]`.
3. A chave aleatória cifra cada item, também com ChaCha20-Poly1305. O dado associado é
   `[formato, versao, id do cofre, id do item]`.
4. O item é um JSON com `title`, `username`, `password`, `url`, `notes` e `updated_at` (segundos desde
   1970), completado com espaços até um múltiplo de 256 bytes.

Trocar a senha-mestra regrava só o cabeçalho. O id do item fica fora da cifra.

Fontes, conferidas em 23/12/2026: RFC 9106 (Argon2; a segunda opção recomendada usa 64 MiB, 3 passagens e
4 vias, e aqui a memória é quatro vezes maior), RFC 8439 (ChaCha20-Poly1305), OWASP Password Storage
Cheat Sheet (mínimo de 19 MiB) e a documentação da Microsoft de `WTSINFOEX_LEVEL1_W` e dos formatos da
área de transferência. Os testes usam os vetores das duas RFCs.

## Usar em outro projeto

`logic.py`, `vault_format.py` e `session.py` não usam Qt. O exemplo guarda na memória e cria, busca,
bloqueia e abre um cofre. Criar e abrir usam 256 MiB de memória por um instante.

```python
from cofre_senhas.logic import Entry, Vault, WrongPassword
from featherbox_kit.data import MemoryData
from featherbox_kit.passwords import check_new, generate

data = MemoryData()  # JsonData("cofre.json") guarda em arquivo; o cofre já chega cifrado a ele
master = "só um exemplo fictício"
check_new(master, master)  # tamanho mínimo e confirmação; o cofre não confere isso

vault = Vault(data)
vault.create(master)
saved = vault.add(Entry(id="", title="Loja Fictícia", username="fulana", password=generate()))
assert "Loja" not in str(data.items("registros"))  # nem o título fica legível

vault.lock()
try:
    vault.unlock("senha errada")
except WrongPassword as error:
    print(error)
else:
    raise AssertionError("deveria recusar")

vault.unlock(master)
assert vault.search("ficticia") == [saved]  # acentos não importam
```

- `create`, `unlock` e `change_password` demoram: em uma tela, chame-os em outra thread. Qualquer
  gravação pode esperar até 5 segundos se outro programa estiver usando o arquivo. `lock` pode ser
  chamado de qualquer thread, mas espera uma gravação em curso.
- `VaultLocked` ao gravar quer dizer que a senha-mestra foi trocada em outro lugar ou que uma cópia foi
  restaurada: peça a senha de novo.
- `session.AutoLock` diz quando bloquear; pergunte a cada 2 segundos e chame `touch()` a cada uso.

Pela linha de comando, as senhas são pedidas sem aparecer e nunca vão por argumento:

```text
python -m cofre_senhas.cli criar --dados cofre.json
python -m cofre_senhas.cli adicionar --dados cofre.json --titulo "Loja" --usuario fulana --gerar
python -m cofre_senhas.cli buscar loja --dados cofre.json
python -m cofre_senhas.cli mostrar "Loja" --dados cofre.json --revelar
python -m cofre_senhas.cli gerar --tamanho 24
```

A tela, com os requisitos dela instalados, abre com `python -m cofre_senhas.ui --dados cofre.json`. Sem
`--dados`, o cofre some ao fechar.

Dois programas podem usar o mesmo arquivo no mesmo computador; um item incluído em outra janela só
aparece ao abrir de novo. Essa proteção não vale entre computadores que sincronizam a pasta (OneDrive,
Dropbox), nem sempre vale em pasta de rede e não impede um editor de gravar por cima.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/cofre_senhas tests/test_cofre_backup.py
```

Os testes usam senhas fictícias e nunca leem a área de transferência de quem os roda.

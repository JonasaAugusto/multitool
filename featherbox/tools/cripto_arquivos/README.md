# Criptografar arquivos (`cripto_arquivos`)

Protege arquivos e pastas com senha e os abre de novo, sem internet, no formato aberto
[age](https://age-encryption.org). O resultado também abre em outros programas age.

> **Senha perdida não tem recuperação.** Ninguém abre o arquivo sem ela, nem quem fez o programa.

- **Entrada:** um arquivo ou uma pasta; para abrir, um `.age` feito com senha, binário ou com
  armadura de texto.
- **Saída (`output_type`):** `arquivo:age`. Um arquivo vira `nome.ext.age`; uma pasta vira
  `nome.tar.age`. Ao abrir, volta o arquivo ou a pasta.
- **Dependências:** `cryptography` (Apache-2.0 ou BSD-3-Clause), em `requirements.txt`.

## O que é garantido

- **O original só é lido.** Nunca é alterado nem apagado. Ele continua legível no disco: cabe a você
  decidir o que fazer com ele. Apagar não destrói os dados de imediato, sobretudo em SSD.
- **Nada é entregue sem conferência.** Depois de criptografar, o arquivo é relido com a senha e
  comparado com o que foi lido do original. Ao descriptografar, o resultado só aparece se o arquivo
  estiver inteiro, e o que foi gravado também é relido.
- **Em erro, falta de espaço ou cancelamento, nada fica para trás.** Um arquivo existente só é trocado
  com a sua confirmação; uma pasta existente, nunca.
- **O resultado vai direto para o destino escolhido**, sem cópia em pasta temporária.

Se o computador desligar no meio, pode sobrar um arquivo ou uma pasta `.parcial-…` ao lado do destino,
talvez com conteúdo decifrado. A próxima descriptografia ali avisa; apagar fica por sua conta.

## Pastas

Datas, pastas vazias e acentos são mantidos. Não entram: donos, permissões do Windows, atributos e
fluxos alternativos. Links, junções e dispositivos ficam de fora e são listados. Se um arquivo não
puder ser lido, ou se a pasta mudar durante a leitura, nada é criado.

Na extração, a pasta inteira é recusada se tiver qualquer item com caminho para fora do destino, link,
arquivo esparso, nome que o Windows não aceita, nome repetido ou que só muda em maiúsculas. Nesse
caso, ainda dá para salvar só o `.tar`, sem extrair.

## Limites

- O nome do arquivo e o tamanho aproximado continuam visíveis.
- Quem recebe o arquivo não tem prova de quem o fez: qualquer pessoa com a senha pode criar outro.
- Até 200 mil itens por pasta e 100 níveis. Cada item extraído é gravado de fato no disco antes do
  próximo, o que leva alguns milissegundos por arquivo.
- Arquivos cifrados para uma chave, em vez de senha, só abrem no programa age.

## Formato e custo

age v1, com a senha derivada por scrypt (N = 2^18, r = 8, p = 1: 256 MiB de memória) e o conteúdo em
blocos de 64 KiB com ChaCha20-Poly1305. A senha é derivada duas vezes ao criptografar, por causa da
conferência. Um arquivo que exija mais de 1 GiB só abre depois de confirmado; mais de 4 GiB, nunca.

Com o [programa age oficial](https://github.com/FiloSottile/age), que pergunta a senha:

```text
age -d -o foto.png foto.png.age
mkdir Fotos
age -d Fotos.tar.age | tar -x -C Fotos
```

Fontes, consultadas em 23/12/2026: [especificação do age](https://c2sp.org/age) e
[vetores de teste](https://github.com/C2SP/CCTV/tree/main/age).

## Usar em outro projeto

`logic` cuida de arquivos e `folders`, de pastas. As duas têm `save_encrypted` e `save_decrypted`, que
só criam o destino se tudo der certo.

```python
import tempfile
from pathlib import Path

from cripto_arquivos import folders, logic
from cripto_arquivos.age_format import WrongPassword

PASSWORD = "senha fictícia de exemplo"

with tempfile.TemporaryDirectory() as temp:
    folder = Path(temp) / "Fotos"
    folder.mkdir()
    photo = folder / "praia.txt"
    photo.write_text("mar", "utf-8")

    logic.save_encrypted(photo, Path(temp) / "praia.txt.age", PASSWORD)
    logic.save_decrypted(Path(temp) / "praia.txt.age", Path(temp) / "volta.txt", PASSWORD)

    skipped = folders.save_encrypted(folder, Path(temp) / "Fotos.tar.age", PASSWORD)
    folders.save_decrypted(Path(temp) / "Fotos.tar.age", Path(temp) / "Volta", PASSWORD)

    try:
        logic.save_decrypted(Path(temp) / "praia.txt.age", Path(temp) / "x.txt", "errada")
    except WrongPassword as error:
        print(error)

    assert (Path(temp) / "volta.txt").read_text("utf-8") == "mar"
    assert (Path(temp) / "Volta" / "praia.txt").read_text("utf-8") == "mar"
    assert skipped == [] and not (Path(temp) / "x.txt").exists()
```

`logic.Job` traz o cancelamento (`job.cancel.set()`) e o andamento (`job.state`), para acompanhar de
outra thread. Os erros esperados são `AgeError`, com mensagem pronta; os de disco, `OSError`, que
`logic.explain` traduz.

Pela linha de comando:

```text
python -m cripto_arquivos.cli criptografar contrato.pdf
python -m cripto_arquivos.cli criptografar Fotos --saida D:\copias\Fotos.tar.age
python -m cripto_arquivos.cli descriptografar Fotos.tar.age --saida Fotos-de-volta
python -m cripto_arquivos.cli --help
```

A senha é digitada sem aparecer. `--senha-na-entrada` a lê da primeira linha da entrada padrão, em
UTF-8. Ela nunca é aceita como argumento nem em variável de ambiente, onde outros programas a veriam.
Sem `--saida`, o resultado fica ao lado do original.

A tela, com os requisitos dela instalados, abre com `python -m cripto_arquivos.ui`.

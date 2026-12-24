# Renomear em lote (`renomear_lote`)

Dá nomes novos a muitos arquivos de uma vez, com prévia, conflitos apontados antes e desfazer.

- **Entrada:** arquivos ou pastas, até 5.000 por vez, e as regras ou os nomes prontos.
- **Saída:** os mesmos arquivos, na mesma pasta, com outro nome. O conteúdo não é lido nem alterado.
- **Dependências:** só a biblioteca padrão do Python.

## Garantias

- **Tudo ou nada:** se um arquivo não pode mudar, os outros voltam ao nome anterior.
- **Nada é substituído:** quem recusa um nome ocupado é o próprio Windows, no instante da troca.
- **Só o arquivo certo:** antes de cada troca, o identificador do arquivo no disco é conferido. Se
  outro programa pôs outro arquivo naquele nome, ele não é tocado.
- **Queda no meio:** o lote inteiro é anotado no histórico antes da primeira mudança. Se o programa ou
  o computador cair, os arquivos podem ficar com nomes como `~renomeando-1a2b3c4d5e6f-3.jpg`; o lote
  aparece como interrompido, e você escolhe desfazer ou concluir. Nada é recuperado sozinho.
- **Desfazer:** devolve o nome e mantém o que foi editado depois. Se o nome original foi ocupado, nada
  muda e a linha é apontada; dá para devolver só os outros.

## Limites

- **Arquivo em uso** por outro programa impede o lote, até ser fechado. Durante a troca (17 segundos
  no teste com 5.000 arquivos), os outros programas não conseguem abrir os arquivos do lote.
- **Arquivo movido de pasta ou apagado** depois não é procurado: consta como não encontrado.
- **OneDrive e outras nuvens:** a mudança de nome chega à nuvem e aos outros computadores. Não renomeie
  a mesma pasta em dois computadores ao mesmo tempo: um não sabe do outro.
- **Pendrive em FAT ou exFAT:** esse formato não identifica o arquivo depois da troca; são usados o
  tamanho e a data. Um arquivo editado depois não é reconhecido ao desfazer, e dois arquivos com o
  mesmo tamanho e a mesma data não entram no mesmo lote.
- **Falha do disco no meio da volta** pode deixar parte com o nome provisório. O lote continua
  pendente, a mensagem diz onde está cada arquivo, e dá para desfazer depois.
- O histórico guarda os 20 últimos lotes. Apagá-lo tira a possibilidade de desfazer.

## Privacidade

Nada sai do computador. O histórico guarda nomes de pastas e de arquivos; pela linha de comando, ele é
um arquivo **sem cifra**, em `renomear_lote/historico.json` dentro de `LOCALAPPDATA`. Use `--historico`
para escolher outro lugar e `--limpar-historico` para apagar os nomes.

## Usar em outro projeto

```python
import tempfile
from pathlib import Path

from featherbox_kit.data import MemoryData
from renomear_lote import apply, journal, plan, rules

with tempfile.TemporaryDirectory() as name:
    folder = Path(name).resolve()
    for photo in ("praia.jpg", "serra.jpg"):
        (folder / photo).write_text(photo)

    items, warnings = plan.collect([folder])
    names = rules.apply_rules(items, rules.Rules(prefix="Férias ", number="after"))
    preview = plan.build(items, names)
    assert preview.ready and not warnings

    # Use JsonData("historico.json") para poder desfazer depois de fechar o programa.
    history = journal.Journal(MemoryData())
    done = apply.rename(preview, history)
    renamed = sorted(path.name for path in folder.iterdir())
    apply.undo(history.last(), history)
    restored = sorted(path.name for path in folder.iterdir())

assert done.complete
assert renamed == ["Férias praia 001.jpg", "Férias serra 002.jpg"]
assert restored == ["praia.jpg", "serra.jpg"]
```

- `plan.build` devolve uma linha por arquivo, com o motivo de cada bloqueio. Mostre os nomes com
  `names.visible`, que revela caracteres enganosos.
- `apply.rename`, `apply.undo` e `apply.finish` devolvem um `Outcome` com `complete`, `message` e
  `failed`. `journal.RenameError` e `FileError` significam que nada mudou, e a mensagem pode ser
  mostrada. As três aceitam `cancel` (um `threading.Event`) e `on_progress` (fração de 0 a 1).
- Ao abrir o programa, consulte `Journal.pending()`: se houver um lote interrompido, pergunte se ele deve
  ser desfeito ou concluído. `apply.inspect` diz onde está cada arquivo.

Pela linha de comando, sem `--aplicar` nada muda:

```text
python -m renomear_lote.cli C:\fotos --prefixo "Férias " --numerar depois
python -m renomear_lote.cli C:\fotos --prefixo "Férias " --numerar depois --aplicar
python -m renomear_lote.cli C:\fotos --csv nomes.csv --aplicar
python -m renomear_lote.cli --desfazer
python -m renomear_lote.cli --pendente
python -m renomear_lote.cli --concluir
```

O CSV tem as colunas `nome_atual` e `nome_novo`, em UTF-8, separadas por vírgula ou ponto e vírgula.

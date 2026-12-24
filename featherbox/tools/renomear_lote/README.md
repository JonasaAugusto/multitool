# Renomear em lote (`renomear_lote`)

Dá nomes novos a muitos arquivos de uma vez, com prévia, conflitos apontados antes e desfazer.

- **Entrada:** arquivos ou pastas, até 5.000 por vez, e as regras, um pedido à IA ou os
  nomes prontos.
- **Saída:** os mesmos arquivos, na mesma pasta, com outro nome. O conteúdo não é lido nem alterado.
- **Dependências:** a lógica só usa a biblioteca padrão; a IA da linha de comando usa o cliente do kit
  (httpx), e a tela, o PySide6.

## Garantias

- **Só com o seu clique:** regra e IA apenas preenchem a prévia, que mostra todos os arquivos. Se a pasta
  mudou depois dela, nada é renomeado e a prévia é refeita.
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
- **OneDrive e outras nuvens:** não testado com o OneDrive real. A mudança de nome chega à nuvem e aos outros computadores. Não renomeie
  a mesma pasta em dois computadores ao mesmo tempo: um não sabe do outro.
- **Pendrive em FAT ou exFAT:** esse formato não identifica o arquivo depois da troca; são usados o
  tamanho e a data. Um arquivo editado depois não é reconhecido ao desfazer, e dois arquivos com o
  mesmo tamanho e a mesma data não entram no mesmo lote.
- **Falha do disco no meio da volta** pode deixar parte com o nome provisório. O lote continua
  pendente, a mensagem diz onde está cada arquivo, e dá para desfazer depois.
- O histórico guarda os 20 últimos lotes. Apagá-lo tira a possibilidade de desfazer.

## Na tela

- A extensão aparece à parte e não muda. Uma linha com problema impede o lote inteiro: corrija o nome ou
  desmarque a linha.
- “Desfazer esta renomeação” vale também depois de fechar e abrir. Um lote interrompido aparece no topo,
  com Desfazer e Concluir.
- Fechar durante a renomeação espera os nomes voltarem. Se passar de um minuto, a janela fecha, o
  trabalho segue, e o lote aparece como interrompido se não chegar ao fim.
- A tela avisa quando a pasta parece sincronizada com a nuvem. Um programa que só copia a pasta em segundo
  plano não é reconhecido.

## O que a IA vê e o que ela pode fazer

- **Só o pedido e os nomes** dos arquivos marcados, com a extensão, saem do computador, depois de você ver
  o texto exato e confirmar. Conteúdo, pasta, tamanho e data nunca vão. Por isso, a IA não sabe o que há
  dentro de `IMG_0001.jpg`.
- **Dados pessoais e senhas reconhecidos** no nome viram marcadores no envio e voltam na sugestão. Nomes de
  pessoas não são reconhecidos: leia a prévia. Se a IA tirar um marcador, a linha fica bloqueada até você
  confirmar o nome.
- **Um nome pode conter uma ordem para a IA.** Ela é orientada a ignorar, o que nem sempre funciona. O
  estrago possível é uma sugestão ruim: a resposta só vale para os códigos enviados, uma vez cada, e passa
  pelas mesmas travas das regras. Pasta, nome reservado, extensão trocada ou nome repetido não passam.
- São até 100 nomes por pedido. Se um pedido falhar, os outros valem, e só ele pode ser refeito.
- Para numerar, prefira as regras: a IA não garante a sequência.

## Privacidade

Sem a IA, nada sai do computador. O histórico guarda nomes de pastas e de arquivos. No Featherbox, ele é
cifrado; na linha de comando e na janela avulsa, é um arquivo **sem cifra**, em
`renomear_lote/historico.json` dentro de `LOCALAPPDATA`. Use `--historico` para escolher outro lugar e
`--limpar-historico` para apagar os nomes.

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

Com IA, passe qualquer objeto com o método `chat` de `featherbox_kit.ai.AIClient`:

```python
import asyncio
import json
import re
import tempfile
from pathlib import Path

from featherbox_kit.ai import ChatResult
from featherbox_kit.outgoing import sending
from renomear_lote import plan, suggest


class FakeAI:
    async def chat(self, messages, **options):
        codes = re.findall(r'"id": "(\w+)"', messages[-1]["content"])
        names = [{"id": code, "nome": "Ata da reunião"} for code in codes]
        return ChatResult(json.dumps({"nomes": names}))


with tempfile.TemporaryDirectory() as name:
    (Path(name).resolve() / "doc1.txt").write_text("")
    items, _ = plan.collect([Path(name).resolve()])
    request = suggest.prepare(items, "nomes claros")
    shown = sending(request.conversations, request.protected)  # mostre antes de enviar
    found = asyncio.run(suggest.suggest(FakeAI(), None, request))
    preview = suggest.review(items, found.names, found.notes)

assert "doc1" in shown.text
assert preview.rows[0].new_name == "Ata da reunião.txt"
```

O módulo `logic` reúne todas essas funções num lugar só. Use sempre `suggest.review`, que bloqueia também o que espera uma decisão (`found.notes`).

Pela linha de comando, sem `--aplicar` nada muda:

```text
python -m renomear_lote.cli C:\fotos --prefixo "Férias " --numerar depois
python -m renomear_lote.cli C:\fotos --prefixo "Férias " --numerar depois --aplicar
python -m renomear_lote.cli C:\fotos --csv nomes.csv --aplicar
python -m renomear_lote.cli C:\fotos --pedir "nomes claros" --ver-envio
python -m renomear_lote.cli C:\fotos --pedir "nomes claros" --aplicar
python -m renomear_lote.cli --desfazer
python -m renomear_lote.cli --pendente
python -m renomear_lote.cli --concluir
```

O CSV tem as colunas `nome_atual` e `nome_novo`, em UTF-8, separadas por vírgula ou ponto e vírgula.

Com `--pedir`, a chave vem da variável `DEEPSEEK_API_KEY`. A resposta da IA muda a cada vez; por isso,
`--pedir` com `--aplicar` mostra a prévia e só renomeia se você digitar `sim`.

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script, nada sai sem `--sim`, que dispensa essa
prévia e essa pergunta, mas não o `sim` antes de renomear.

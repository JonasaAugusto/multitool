# Espaço em disco (`espaco_disco`)

Mostra quais pastas e arquivos mais ocupam uma unidade ou pasta, em lista e em mapa de blocos.

- **Entrada:** uma unidade ou pasta. Nada é lido antes do clique em Analisar.
- **Saída (`output_type`):** `texto`, na tela; em texto ou JSON pela linha de comando.
- **Dependências:** só a biblioteca padrão do Python; a tela usa o PySide6.

## Só leitura

A ferramenta não apaga, não move, não renomeia e não abre arquivos: ela lista as pastas e lê os
tamanhos. "Mostrar no Explorer" abre a pasta com o item selecionado, sem executá-lo.

Para liberar espaço, use esse botão e apague pelo próprio Explorer, onde o arquivo vai para a Lixeira do
Windows e dá para voltar atrás. O espaço só volta quando a Lixeira é esvaziada. Não apague o que você não
reconhece, sobretudo em `Windows`, `Arquivos de Programas` e `AppData`; para arquivos do sistema, use
Configurações > Sistema > Armazenamento.

## Como ler os números

- **No disco** é o espaço ocupado de fato; **aparente** é o tamanho do conteúdo. Eles diferem em
  arquivos compactados, esparsos ou que estão na nuvem, e no arredondamento de cada arquivo.
- **OneDrive e outras nuvens:** um arquivo "somente online" conta só o que ocupa aqui, em geral zero, e
  nunca é baixado. O resumo diz quanto há na nuvem. Uma pasta que só existe na nuvem não é aberta e
  aparece entre os itens não lidos.
- **Links e junções** são contados, mas não seguidos: o destino não entra na soma.
- **Itens não lidos** (sem permissão, por exemplo) são contados e listados. A pasta que os contém fica
  marcada como incompleta, e o espaço real pode ser maior.
- **Análise cancelada** mostra o que já tinha sido lido, com o aviso de resultado parcial.
- O mapa mostra a pasta atual: até 200 blocos, com o restante somado em "Outros". As listas têm até 200
  linhas. O que não ocupa espaço no disco não tem bloco.

No teclado, as setas andam pelo mapa, Enter entra na pasta e Backspace volta.

## Diferenças para o Explorer do Windows

Os totais podem não bater com as Propriedades do Windows:

- pastas sem permissão, como `System Volume Information`, ficam de fora;
- um arquivo com vários nomes (link físico) conta uma vez só, mas os menores que 1 MB podem contar em
  dobro;
- áreas do sistema de arquivos, pontos de restauração e cópias de sombra não são arquivos comuns e não
  aparecem;
- arquivos minúsculos guardados na tabela do NTFS contam um bloco inteiro.

## Privacidade e limites

- Nada sai do computador, e os nomes dos arquivos não são gravados nem registrados.
- A análise é um retrato do momento: o que mudar depois só aparece em uma nova análise.
- Numa pasta de rede que não responde, a leitura só para quando o Windows desistir dela. A tela fica
  livre depois de 2 segundos.
- O Explorer pode não conseguir mostrar um item com caminho de mais de 260 caracteres.

## Usar em outro projeto

```python
import tempfile
import threading
from pathlib import Path

from espaco_disco import logic

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    (root / "fotos").mkdir()
    (root / "fotos" / "praia.jpg").write_bytes(b"x" * 9000)
    (root / "nota.txt").write_bytes(b"x" * 100)

    # De outra thread, leia progress para mostrar o andamento e chame cancel.set() para parar.
    progress, cancel = logic.Progress(), threading.Event()
    report = logic.scan(root, progress, cancel)

assert report.root.file_count == 2
assert report.root.logical == 9100
assert [folder.name for folder in logic.largest_folders(report)] == ["fotos"]
assert Path(report.largest_files[0][0]).name == "praia.jpg"
assert not report.cancelled and report.error_count == 0
```

`report.errors` traz as primeiras mensagens do que não pôde ser lido, e `report.cancelled` diz se a
análise parou no meio. Uma pasta que não pode ser analisada levanta `logic.DiskError`, com mensagem em
português. `logic.visible` troca caracteres enganosos de um nome antes de mostrá-lo.

`layout.squarify` calcula o mapa de blocos sem Qt, e `explorer.reveal` seleciona um item no Explorer.

Pela linha de comando:

```text
python -m espaco_disco.cli C:\pasta --limite 10
python -m espaco_disco.cli C:\pasta --json --saida espaco.json
```

A tela, com os requisitos dela instalados, abre com `python -m espaco_disco.ui`.

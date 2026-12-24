# Comparador de diff (`diff_compare`)

Compara dois textos, dois documentos JSON ou duas imagens. **A comparação é local**; explicar com IA
é opcional e só acontece por clique.

- **Texto:** lado a lado, com opção de ignorar espaços extras e maiúsculas; exporta `.diff`
  unificado (sempre do texto original, sem aplicar as opções de ignorar). Até 5 MB / 20 mil linhas.
- **JSON:** diferença estrutural por caminho (`$.a.b[0]`); a ordem das chaves não conta e a ordem
  das listas pode ser ignorada. Chaves repetidas, `NaN` e `Infinity` são recusados. Exporta
  relatório `.json`.
- **Imagens:** lado a lado, com mapa das diferenças pixel a pixel, tolerância por canal e
  exportação em PNG. A orientação EXIF é aplicada; tamanhos diferentes contam como diferença.
- **Explicar com IA (só texto):** resume o diff, comenta os pontos principais e sugere a mensagem de
  commit. Veja "O que é enviado à IA".
- **Dependências:** `Pillow` (licença MIT-CMU), em `requirements.txt`; extra
  `pip install .[diff_compare]`.
- **Saída (`output_type`):** `arquivo:diff`, `arquivo:json`, `arquivo:png` (só ao pedir a
  exportação; use Salvar) e `texto` (explicação e mensagem de commit).
- **Parâmetros pré-configuráveis:** `modo` (`texto`, `json`, `imagem`).

## O que é enviado à IA

- Só depois de "Enviar agora", e exatamente o que a prévia mostra: o diff unificado, com os nomes A e
  B no lugar dos nomes dos arquivos, e as instruções. As opções de ignorar não valem para esse diff.
- Senhas, chaves e tokens reconhecidos viram marcadores, sempre, e a linha deles é apontada. Dados
  pessoais também, a menos que você desligue a caixa. O que não tem formato conhecido, como nomes e
  uma senha solta, não é reconhecido: leia a prévia.
- Um diff com mais de 60 mil caracteres é recusado. Acima de 20 mil, ele vai em mais de um pedido,
  dividido entre linhas e sem perder nada; a prévia mostra todos. Se uma parte ficar sem resposta, a
  explicação sai marcada como incompleta, diz quais linhas faltaram e não sugere commit.
- Cancelar guarda as partes que já chegaram e mostra a explicação como incompleta: o próprio texto, que
  é o que se copia, começa com o que ficou de fora. "Pedir o que falta" envia só o resto, com a própria
  prévia. As respostas ficam na memória: antes de pedir outra explicação ou fechar a tela, ela oferece
  salvar o que não foi salvo. O arquivo pode ter trechos dos textos, sem máscara. Na linha de
  comando, Ctrl+C no meio escreve o que chegou, com a mesma marca.
- O trecho e o arquivo (A ou B) que a IA cita são procurados no diff; o que não está lá aparece como
  "não conferido". A explicação em si não pode ser conferida: revise.
- A ferramenta não faz commit, não executa comandos e não altera arquivos. Crases e linhas de comando
  são retiradas da mensagem sugerida.

## Usar em outro projeto

`logic.text_diff`, `logic.json_diff` e `logic.image_diff` fazem as três comparações. Não usam Qt nem
internet. `explain.prepare` monta o pedido de explicação, sem enviar.

```python
import tempfile
from pathlib import Path

from PIL import Image

from diff_compare.explain import check_commit, prepare
from diff_compare.logic import DiffError, image_diff, json_diff, text_diff, unified

result = text_diff("um\ndois\n", "um\ntrês\n")
assert not result.equal and result.changed == 1
assert "+três\n" in unified("um\ndois\n", "um\ntrês\n", "antigo.txt", "novo.txt")

changes = json_diff('{"a": 1, "b": 2}', '{"b": 2, "a": 3}')
assert [(c.path, c.left, c.right) for c in changes] == [("$.a", 1, 3)]

with tempfile.TemporaryDirectory() as folder:
    left, right = Path(folder) / "a.png", Path(folder) / "b.png"
    image = Image.new("RGB", (10, 10), "white")
    image.save(left)
    image.putpixel((3, 4), (0, 0, 0))
    image.save(right)
    images = image_diff(left, right)
    assert images.changed == 1 and images.box == (3, 4, 4, 5)
    (Path(folder) / "diferencas.png").write_bytes(images.diff_png)

try:
    json_diff("{", "{}")
except DiffError as error:
    print(error)

request = prepare(unified("a\n", "contato: ana@exemplo.com\n"))  # nada é enviado aqui
assert "ana@exemplo.com" not in request.sending().text
assert check_commit("Corrige `soma`") == ("Corrige soma", ())
```

Para enviar, passe um cliente com o método `chat` de `featherbox_kit.ai.AIClient`:

```python
result = await explain(client, None, request)  # de diff_compare.explain
print(render(result), result.warnings, result.complete)
```

`text_diff` compara as linhas sem o fim delas: se só as quebras mudam (CRLF e LF), `equal` é
verdadeiro e `only_line_endings` avisa. Para ler arquivos sem alterar as quebras, use
`logic.read_text`. Imagens vão até 40 megapixels.

Pela linha de comando:

```text
python -m diff_compare.cli texto antigo.txt novo.txt
python -m diff_compare.cli json antes.json depois.json --ignorar-ordem --saida mudancas.json
python -m diff_compare.cli imagem a.png b.png --tolerancia 5 --saida diferencas.png
python -m diff_compare.cli explicar antigo.py novo.py --ver-envio
python -m diff_compare.cli explicar antigo.py novo.py --so-commit
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

O **código de saída** é o do `diff`: 0 se iguais, 1 se diferentes e 2 em caso de erro. Só `explicar`
foge disso: 0 se deu certo, 1 em caso de falha ou de explicação incompleta e 2 se o uso estiver errado. Ele usa a chave da variável
`DEEPSEEK_API_KEY`, e `--ver-envio` mostra o pedido sem enviar nem exigir chave. Na linha de
comando, CRLF e LF contam como diferença, a menos que `--ignorar-espacos` esteja ligado. O resultado
é gerado mesmo quando não há diferença: texto vazio, lista `[]` ou a imagem sem marcas. `-` no lugar
de um dos arquivos lê da entrada padrão. Um arquivo existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m diff_compare.ui`.

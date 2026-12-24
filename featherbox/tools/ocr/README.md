# Extrator de texto (`ocr`)

Extrai o texto de fotos, capturas de tela e documentos escaneados, com bom suporte a português, no
próprio computador. Funciona sem internet: os modelos vêm dentro do pacote Python.

- **Entrada:** imagens png, jpg, webp, bmp, tiff (várias páginas) ou gif (primeiro quadro), uma ou
  várias, ou uma imagem copiada ("Colar imagem copiada").
- **Saída (`output_type`):** `texto` (editável e copiável na tela), `arquivo:txt` e `arquivo:json`
  (trechos com posição e confiança). Vai para a área temporária; use Salvar. Os campos separados
  pela IA saem em `arquivo:csv` ou JSON.
- **Parâmetros pré-configuráveis:** `formato` (`txt`/`json`), `disposicao`
  (`linhas`/`paragrafos`). Nenhum deles usa IA nem envia nada.

## Motor e licenças

Modelos PP-OCRv6 "small" (PaddleOCR, Apache-2.0) executados na CPU por `rapidocr` (Apache-2.0) e
ONNX Runtime (MIT, com a telemetria desativada). Dependências em `requirements.txt`; o `rapidocr`
traz ainda `opencv-python-headless` (Apache-2.0; a DLL do FFmpeg, LGPL, que vem no wheel não é usada nem
vai no executável),
`shapely` (BSD; inclui a GEOS, LGPL), `pyclipper` (MIT) e `omegaconf` (BSD).

Origem e licença dos modelos: `featherbox_kit/ocr/LICENCAS.md`.

No executável, o `packaging/featherbox.spec` inclui os dados do pacote `rapidocr` (arquivos
`.yaml` e modelos).

## Comportamento

- Roda num processo separado; a memória volta ao sistema ao terminar.
- Correções feitas na tela entram no arquivo salvo. No `.json`, elas vão em `texto_corrigido`, com um
  aviso, e o reconhecimento original continua inteiro em `documentos`; sem correção, o `.json` é a
  lista de documentos de sempre.
- Mudar a disposição, extrair de novo ou usar "Voltar ao texto reconhecido" refaz o texto: se ele foi
  corrigido, a tela pergunta antes.
- Imagens deitadas ou de cabeça para baixo são detectadas quando a primeira leitura é duvidosa.
- Capturas muito altas são lidas em faixas.
- Imagem colada vira um PNG temporário, apagado ao fim da leitura.

## Melhorar com IA (opcional)

A leitura é sempre local. O cartão "Melhorar com IA" envia **só o texto** à DeepSeek, e só depois da
prévia, que mostra exatamente o que sai. A imagem nunca sai do computador. Sem chave ou sem internet,
o resto funciona igual.

- **Máscara:** e-mail, CPF, CNPJ, telefone, CEP, cartão, Pix e senhas reconhecidas viram marcadores e
  voltam aqui. Nomes, endereços e o nome do arquivo (nos títulos `=== nota.png ===`, quando há mais de
  um) não são reconhecidos: leia a prévia.
- **Corrigir erros de leitura:** as mudanças vêm da comparação dos dois textos, não do que a IA diz ter
  feito. Entram sozinhas as que parecem erro de leitura (acento, "rn" no lugar de "m"). As que mexem em
  número, data, valor, código, nome, sigla, endereço, negação ou dado mascarado, e as que apagam ou
  acrescentam palavras, começam **fora do texto**, com "Confira". O texto só muda em "Aplicar ao texto",
  e "Desfazer" volta atrás.
- **Separar em campos:** cada valor é procurado, igual, no texto. "Está no texto" não prova que o valor é
  daquele campo: compare com o trecho. Valor curto ("10") só conta com a linha de onde saiu. Valor que
  não está no texto aparece como "não encontrado no texto"; campo que não existe fica vazio.
- **Resposta interrompida** não vale como completa. Texto longo vai em blocos de 12 mil caracteres: o
  bloco que falhou fica como estava e é listado. Nenhum pedido é refeito sozinho.
- **Cancelar** guarda os blocos que já chegaram e mostra a correção como incompleta, com as linhas que
  faltam. "Pedir o que falta" envia só o resto, com a própria prévia, e mantém o que você já aceitou ou
  recusou. As respostas ficam na memória: antes de trocar a leitura ou fechar a tela, ela
  oferece salvar a correção e os campos que não foram salvos.
- **Correção incompleta aplicada** continua marcada: o texto copiado e o arquivo salvo começam com
  `[Correção por IA incompleta. Sem corrigir: linhas …]`, e o arquivo se chama `…-parcial`. No JSON, o
  aviso é o campo `correcao_incompleta`. Copiar um trecho com Ctrl+C não leva o aviso.
- O texto da imagem é tratado como dado. Uma ordem escrita na imagem ainda pode confundir a IA; por isso
  a conferência é feita no computador.

Limites: 100 mil caracteres ou 5 mil linhas por vez. Uma palavra comum trocada por outra quase igual
("filhos" e "filhas") entra na lista sem "Confira". Se o OCR leu um número errado, a IA não tem como
saber: só a imagem diz.

## Limitações

- Texto em colunas é lido linha a linha, atravessando as colunas (bom para recibos e tabelas, ruim
  para jornais).
- Não preserva formatação nem reconhece fórmulas. Manuscrito é pouco confiável.
- PDF não é aceito: use o conversor para gerar PNG das páginas.
- No modo "unir em parágrafos", o hífen de fim de linha é mantido ("quinta-feira"), inclusive
  quando era apenas separação de sílabas.

## Usar em outro projeto

`logic.extract` recebe os caminhos das imagens e devolve um documento por arquivo; `logic.to_text` e
`logic.to_json` montam a saída. Não usa Qt nem internet. A leitura roda em outro processo, por isso
o programa que chama precisa da guarda `if __name__ == "__main__":`.

```python
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ocr import logic


def main():
    with tempfile.TemporaryDirectory() as folder:
        picture = Path(folder) / "aviso.png"
        image = Image.new("RGB", (760, 120), "white")
        font = ImageFont.load_default(40)  # a fonte que vem no Pillow não tem acentos
        ImageDraw.Draw(image).text((30, 35), "Total do recibo: R$ 1.234,56", "black", font)
        image.save(picture)

        documents = logic.extract([picture])
        text = logic.to_text(documents)
        assert "1.234,56" in text
        print(text)

        try:
            logic.extract([Path(folder) / "nao-existe.png"])
        except logic.OcrError as error:
            print(error)


if __name__ == "__main__":
    main()
```

- `extract` bloqueia até terminar: em uma interface, chame em outra thread. `cancel` recebe um
  `threading.Event`, e `on_status` uma função chamada a cada avanço.
- Com vários arquivos, o que não pôde ser lido volta com `error` preenchido; com um só, `extract`
  levanta `OcrError`, com mensagem em português.
- `to_text(documents, "paragrafos")` une as linhas; `to_json` traz posição e confiança.
- Outra ferramenta que só precise do OCR usa direto `featherbox_kit.ocr.runner.extract`.

`improve` corrige ou separa em campos um texto que você já tem. Aceita qualquer IA com o método `chat`
de `featherbox_kit.ai.AIClient`; esta é de mentira e não usa rede nem chave:

```python
import asyncio
import json

from featherbox_kit.ai import ChatResult
from ocr import improve


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Resposta ruim de propósito: além de corrigir "rnesa", mudou o valor.
        return ChatResult(json.dumps({"texto_corrigido": "Uma mesa\nTotal: 1.260,90"}))


request = improve.prepare_correction("Uma rnesa\nTotal: 1.250,90")
print(improve.preview(request).text)  # exatamente o que será enviado
result = asyncio.run(improve.correct(MinhaIA(), None, request))
safe = [i for i in range(len(result.edits)) if i not in result.risky]
assert improve.accept(result, safe) == "Uma mesa\nTotal: 1.250,90"
assert improve.accept(result, []) == result.before
```

`improve.prepare_structure(texto, "data, total")` e `improve.structure` devolvem os campos, com `ok` e
`state` em cada um. `result.warnings` e `result.missing` precisam aparecer para quem usa.

Pela linha de comando:

```text
python -m ocr.cli foto.png
python -m ocr.cli pagina1.png pagina2.png --disposicao paragrafos --saida texto.txt
python -m ocr.cli recibo.jpg --formato json > recibo.json
python -m ocr.cli recibo.jpg --corrigir --ver-envio
python -m ocr.cli recibo.jpg --corrigir --saida recibo.txt
python -m ocr.cli recibo.jpg --estruturar "data, CNPJ, total" --saida recibo.csv
```

`--corrigir` e `--estruturar` enviam o texto à DeepSeek, com a chave da variável `DEEPSEEK_API_KEY`;
`--ver-envio` só mostra o que sairia. Antes de enviar, o comando mostra no terminal as instruções e o texto
exatos, já mascarados, e só envia se você responder `s`. Sem ninguém no terminal, como num script, nada
sai sem `--sim`, que dispensa a prévia e a pergunta.

As mudanças que pedem conferência ficam como estavam e são listadas
no stderr: `--aceitar-numeros` aplica as de números, datas, valores e códigos, e `--aceitar-tudo`, todas.
Se algum bloco ficar sem resposta, ou com Ctrl+C no meio, sai o que chegou, com o aviso no começo do
texto (ou em `correcao_incompleta`, no JSON) e código 1.

O andamento e os avisos vão para o stderr. Um arquivo ruim não impede a leitura dos outros; o código
de saída é 1 se nenhum foi lido. Um destino existente só é trocado com `--substituir`. No PowerShell
5, prefira `--saida`, porque `>` altera o conteúdo.

A tela, com os requisitos dela instalados, abre com `python -m ocr.ui`.

## Medição

Em um conjunto sintético de textos em português (fontes pequenas, baixo contraste, JPEG forte,
sombra, perspectiva, rotação leve, fundo escuro), o erro médio por caractere ficou perto de 0,1%.
Fotos reais, papel amassado e manuscrito terão resultado pior.

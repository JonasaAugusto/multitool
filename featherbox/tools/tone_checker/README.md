# Verificador de tom (`tone_checker`)

Diz se uma mensagem soa adequada, agressiva ou confusa, aponta os trechos e, se pedido, reescreve
mantendo a forma como você escreve. O resultado vai para uma caixa editável.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** mensagem, contexto (opcional) e amostras do seu estilo (opcional).
- **Saída (`output_type`):** `texto` (análise e texto editável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `texto`, `contexto`. Preencher parâmetros nunca envia nada.
- **Privacidade:** os botões mostram o texto exato que vai sair; só o “Enviar agora” envia. As
  amostras de estilo vão apenas na reescrita e só são guardadas (cifradas, entram no backup) em
  “Salvar meu estilo”. “Esquecer” apaga. E-mail, telefone, CPF e outros dados pessoais reconhecidos
  viram códigos, a menos que você desmarque a caixa; senhas, chaves e tokens reconhecidos, sempre.
  Nomes e endereços não são reconhecidos. O conteúdo colado é tratado como dado, não como instrução
  (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Citação conferida:** o trecho mostrado entre aspas é recortado da sua mensagem. Se a IA citar
  algo que não está lá, o problema aparece como “Citação não conferida”, sem o trecho.
- **Reescrita conferida:** a tela mostra o original acima da reescrita e avisa sobre número,
  moeda, unidade, data, horário, link, nome, negação e condição ou compromisso (multa, prazo,
  “se”, “até”…) que saiu, entrou ou mudou, e sobre trecho copiado das amostras.
- **Palavras que mudaram:** lista neutra, sem dizer que há erro, das palavras que sumiram e das que
  apareceram. Serve para achar a troca que os avisos não reconhecem: cor, lugar, pessoa, produto.
- **Versões:** uma resposta nova não apaga a anterior nem o que você editou; “Voltar à versão
  anterior” traz os dois de volta. As versões somem ao fechar a tela.
- **Quanto a conferência acerta:** em 40 casos inventados, escritos antes de rodar e sem ajuste
  depois, os avisos pegaram **6 de 20** mudanças de fato e deram **3 alarmes falsos em 20** mudanças
  só de tom. As 14 que passaram eram trocas de palavra comum (“preta” por “branca”, “irmão” por
  “primo”); todas aparecem na lista de palavras. Sem aviso, portanto, não quer dizer sem mudança.
- **Limites:** 8.000 caracteres de mensagem, 8.000 de amostras e 500 de contexto; acima disso, o
  pedido é recusado, nunca cortado. A conferência compara formatos e listas de palavras, não o
  sentido: “a azul” por “a vermelha” passa sem aviso, e uma negação retirada só pelo tom gera aviso.
  Nome no começo da frase só é percebido em chamamento (“Ana, …”) ou assinatura. Em contrato,
  cobrança ou processo, não substitui orientação profissional.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from tone_checker import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "tom": "agressivo",
            "explicacao": "Soa como cobrança.",
            "pontos": [{"trecho": "Cadê", "problema": "é seco", "sugestao": "peça com gentileza"}],
            "reescrita": "Oi! Consegue me mandar o relatório?",
        }
        return ChatResult(json.dumps(reply), usage=Usage(200, 60, 260))


async def main():
    request = logic.prepare(
        "Cadê o relatório?", context="colega de equipe", style="Oi! Tudo bem?", rewrite=True
    )
    try:
        result = await logic.review(MinhaIA(), None, request)
    except AIError as error:
        print("A análise falhou:", error)
        return
    print(logic.TONES[result.tone])
    print(logic.render_analysis(result))
    print(result.text)
    print(logic.render_alerts(result) or "Nada a conferir.")
    assert result.tone == "agressivo" and result.rewritten
    assert result.text == "Oi! Consegue me mandar o relatório?"
    assert result.usage.total_tokens == 260
    assert result.issues[0].found and not result.alerts


asyncio.run(main())
```

Sem `rewrite=True`, a IA só analisa, o estilo não entra no pedido e `result.text` é a mensagem
original. `request.sending()` descreve o que sairia, para mostrar antes de enviar, e
`personal=False` em `prepare` libera os dados pessoais. `result.alerts` traz o que conferir e
`logic.render_words(result)`, as palavras que mudaram;
`issue.found` é falso, e `issue.excerpt` vazio, quando a citação não está na mensagem. Entrada vazia ou grande demais levanta `InputError` já em `prepare`, antes de qualquer
envio. Falha de conexão, de chave ou resposta cortada ou fora do formato levanta `AIError`. O segundo argumento
de `review` é o nome do modelo; `None` usa o padrão do cliente.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A mensagem, o contexto e,
na reescrita, o estilo saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.review(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m tone_checker.cli mensagem.txt --contexto "cliente antigo"
python -m tone_checker.cli mensagem.txt --reescrever --ver-envio
python -m tone_checker.cli - --reescrever --estilo meus-emails.txt --uso --sim < mensagem.txt
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

A saída padrão traz o tom, a análise e, com `--reescrever`, a nova versão; avisos, palavras que mudaram, tokens e erros vão para
o stderr. `--ver-envio` mostra o que sairia, sem enviar nem exigir chave, e `--sem-mascara` libera os
dados pessoais. O estilo é lido do arquivo a cada vez e nunca é guardado. `--saida` grava em arquivo, e um
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m tone_checker.ui`, e o estilo salvo
some ao fechar. Para guardá-lo, use `python -m tone_checker.ui --dados tom.json`. **Esse arquivo não
é cifrado**, ao contrário do que acontece no Featherbox.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/tone_checker
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.

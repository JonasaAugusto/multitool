# Assistente de prompt (`prompt_assistant`)

Descreva com suas palavras o que você quer e receba um prompt estruturado para colar em outra IA,
com a explicação do que foi melhorado e perguntas sobre o que ainda falta.

- **IA:** DeepSeek Flash. A descrição só é enviada ao clicar em **Criar prompt** e sai do
  computador. É tratada como matéria-prima, não como instrução (isso reduz, mas não elimina, o
  risco de injeção de prompt).
- **Entrada:** descrição (até 20.000 caracteres), destino (`geral`, `chat`, `codigo`, `imagem`,
  `sistema`) e idioma do prompt (`pt`, `en`).
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). Nada é gravado em disco.
- **Dependências:** nenhuma além do núcleo.
- **Parâmetros pré-configuráveis:** `pedido`, `destino`, `idioma` (só preenchem a tela).
- **Reuso fora do app:** `logic.build_messages(pedido, "codigo", "en")` e
  `await logic.improve(cliente, modelo, mensagens)`, sem Qt.

## Exemplo

Entrada: `quero um roteiro de testes para um formulário de cadastro`

Saída: um prompt com objetivo, contexto, formato esperado e marcadores como
`[campos do formulário]` para completar antes de usar.

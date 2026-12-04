# Tradutor técnico PT↔EN (`tech_translator`)

Traduz entre português e inglês mantendo o contexto técnico: código, comandos, identificadores e
termos consagrados (deploy, commit, cache) não são traduzidos.

- **IA:** DeepSeek Flash. O texto só é enviado ao clicar em **Traduzir** e sai do computador. É
  tratado como dado: ordens escritas nele são traduzidas, não obedecidas (isso reduz, mas não
  elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 30.000 caracteres), sentido (`auto`, `pt-en`, `en-pt`) e contexto ou
  glossário opcional.
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). Nada é gravado em disco.
- **Dependências:** nenhuma além do núcleo.
- **Parâmetros pré-configuráveis:** `texto`, `direcao` (só preenchem a tela).
- **Reuso fora do app:** `logic.build_messages(texto, "en-pt")` e
  `await logic.translate(cliente, modelo, mensagens)`, sem Qt.

## Exemplo

Entrada: `Faz o rollback do deploy antes de abrir o pull request.`

Saída esperada (aproximada): `Roll back the deploy before opening the pull request.`

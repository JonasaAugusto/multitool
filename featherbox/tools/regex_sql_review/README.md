# Revisor de regex e SQL (`regex_sql_review`)

Cole uma expressão regular ou uma query SQL: a DeepSeek explica em português, passo a passo, e
aponta problemas de lógica, desempenho e segurança, com uma versão sugerida.

- **IA:** DeepSeek V4-Pro (`ai_model = "pro"`), com `reasoning_effort="high"`. O conteúdo só é
  enviado ao clicar em **Revisar** e sai do computador. É tratado como dado, não como instrução
  (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** trecho (até 20.000 caracteres), tipo (`auto`, `regex`, `sql`), banco ou motor e
  contexto opcionais.
- **Saída (`output_type`):** `texto` (análise e versão sugerida, com botões Copiar).
- **Segurança:** nada do que é colado ou sugerido é executado ou compilado pelo app. A análise é
  uma opinião de IA: ausência de apontamentos não significa que o trecho é seguro.
- **Dependências:** nenhuma além do núcleo.
- **Parâmetros pré-configuráveis:** `texto`, `tipo`, `dialeto` (só preenchem a tela).
- **Reuso fora do app:** `logic.build_messages(sql, "sql", "PostgreSQL")` e
  `await logic.review(cliente, modelo, mensagens)`, sem Qt.

## Exemplo

Entrada: `SELECT * FROM pedidos WHERE YEAR(criado_em) = 2026`

Esperado: explicação da consulta e aviso de que a função sobre a coluna costuma impedir o uso de
índice, com sugestão de filtro por intervalo de datas.

# Extrator de tarefas (`task_extractor`)

Cole um e-mail, uma conversa ou um briefing bagunçado e receba uma lista de afazeres com
prioridade, prazo, responsável e detalhes, além dos pontos que vale confirmar.

- **IA:** DeepSeek Flash. A mensagem só é enviada ao clicar em **Extrair tarefas** e sai do
  computador (junto com a data de hoje, para resolver prazos relativos). É tratada como dado, não
  como instrução (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 30.000 caracteres).
- **Saída (`output_type`):** `tarefas`, `json`, `arquivo:md`, `arquivo:csv`, `arquivo:json`. A
  tabela é editável e só as linhas marcadas são copiadas ou exportadas.
- **CSV:** UTF-8 com BOM, separado por `;`; textos que pareçam fórmula recebem um apóstrofo.
- **Persistência:** nada é guardado; arquivos vão para a área temporária (use Salvar).
- **Dependências:** nenhuma além do núcleo.
- **Parâmetros pré-configuráveis:** `texto`, `formato` (só preenchem a tela).
- **Reuso fora do app:** `logic.build_messages(texto)` e
  `await logic.extract(cliente, modelo, mensagens)`, sem Qt.

## Exemplo

Entrada: `Oi! Consegue revisar a documentação até sexta? E alguém precisa atualizar o logo.`

Saída (Markdown, aproximada):

```markdown
- [ ] Revisar a documentação (prioridade média; prazo: sexta)
- [ ] Atualizar o logo (prioridade baixa)
```

# Featherbox: especificação

Fonte da verdade para quem for implementar as próximas partes. Contrato técnico de ferramenta em
[NOVA-FERRAMENTA.md](NOVA-FERRAMENTA.md).

## 1. Conceito

App desktop pessoal para Windows 11, em português, do tipo "canivete suíço": cada ferramenta é um
módulo independente que se registra por um manifesto. Uso pessoal e peça de portfólio (repositório
público, licença MIT). Diferencial: **leveza e baixo uso de memória**, com carregamento preguiçoso.

## 2. Decisões fechadas

| Tema | Decisão |
|---|---|
| Interface | Python 3.12 + PySide6 (Essentials). Não usar Tauri nem Supabase. |
| Visual | QSS próprio (estilo Fluent) e `qt-material` (estilo Material), claro e escuro. **Sem PySide6-Fluent-Widgets** (GPLv3, incompatível com publicar sob MIT). |
| Banco | DuckDB embarcado; extensão `vss` embutida no executável; dados sensíveis cifrados (Fernet). |
| Chaves | Chave de dados protegida por DPAPI; backup portátil cifrado por senha de recuperação (scrypt). |
| IA | Só DeepSeek, um cliente único; chave do próprio usuário; envio somente por ação dele. |
| Modelos | `deepseek-flash` (linha Flash) e `deepseek-v4-pro`, divididos por ferramenta (seção 6). |
| Transcrição | Whisper **large-v3**, carregado só ao abrir a ferramenta, de preferência em processo separado. |
| Empacotamento | PyInstaller, pasta única. |
| Bibliotecas de apoio | pydantic-settings, loguru, qasync + httpx, APScheduler, pytest + pytest-qt, ruff, pre-commit (ruff, gitleaks), pip-audit no CI, google-api-python-client + google-auth(-oauthlib). |

## 3. Base (entregue)

- Sidebar por categorias (Mídia, Dev, Produtividade, Segurança) que expande (ícone e nome) e
  recolhe (só ícone); botão Início; Lixeira fixa no canto inferior com contador.
- Início: grade de ferramentas e busca textual.
- Nada persistente por padrão: arquivo gerado vai para o staging; toda ferramenta que gera arquivo
  tem Salvar (diálogo nativo). Não salvo aparece na Lixeira com **Visualizar** (com Salvar),
  **Restaurar** (não é "desfazer exclusão": promove a salvo perguntando o destino) e Excluir;
  "Esvaziar lixeira"; limpeza automática após prazo configurável. Intermediários de processamento
  são apagados ao fim da operação, sem passar pela Lixeira.
- Bandeja do sistema; o X abre modal ("Fechar app e ocultar" ou sair); ícone da bandeja reflete
  serviços ativos; menu com abrir, liga/desliga do Ping e sair de verdade. Sem iniciar com o Windows.
- Configurações no DuckDB: intervalo do ping, retenção da Lixeira, estado
  inicial da sidebar, tema (Fluent/Material, claro/escuro), chave DeepSeek, backup (conta Google,
  backup agora, exportar e importar).
- Senha de entrada opcional, escolhida na 1ª abertura, com código de recuperação; não cifra os dados (a DPAPI já faz isso) e não entra no backup. A sessão persiste até "Sair".
- Backup no Google Drive (OAuth, escopo `drive.file`, pasta "Featherbox Backup", um zip atualizado
  pelo mesmo ID), disparado por mudança confirmada e no fechamento real; sem chaves ou tokens no zip.
- Registro automático de ferramentas, com as duas primeiras: QR Code e Ping/uptime.

## 4. Ferramentas pendentes

Cada linha é uma pasta em `featherbox/tools/`. Estado atual: o que existir na pasta e passar na
"definição de pronto" está feito; esta lista é o escopo.

### Sem IA

| Ferramenta | Escopo | Categoria |
|---|---|---|
| Transcrição | Whisper large-v3 (modelo baixado sob demanda em `ctx.models_dir`) | Mídia |
| Comparador de diff | texto, JSON, duas imagens lado a lado | Dev |
| Metadados | EXIF de foto, metadados de PDF e áudio | Mídia |
| Paleta de imagem | códigos hex a partir de imagem | Mídia |
| PDF | separar páginas e juntar PDFs (sem PyMuPDF, que é AGPL) | Produtividade |
| Diagrama de projeto | Mermaid a partir da estrutura de pastas ou descrição | Dev |
| Imagem em lote | redimensionar, cortar, marca d'água | Mídia |
| QR Wi-Fi/vCard/PIX | extensão do QR, com lote por CSV | Produtividade |
| Favicons/ícones | conjunto completo de tamanhos a partir de uma imagem | Dev |
| Snippets | comandos e trechos com busca; copiar e **Rodar** em terminal embutido (PowerShell/cmd); execução só por clique, mostrando o comando; antes, revisão por IA que sinaliza risco (avisa, não bloqueia) | Dev |
| OCR | texto a partir de imagem, escrito do zero | Mídia |
| Conversor/compactador | áudio, vídeo, imagem e documentos (ffmpeg e libs específicas; atenção a licenças) | Mídia |
| Tokens de design de site | extrai cores e fontes de uma URL | Dev |
| Painel de status | situação dos projetos do usuário, aproveitando o Ping (endereços só no banco) | Dev |

### Com IA (DeepSeek)

Dados fake via chat (JSON); resumo de PDF/artigo (arquivo ou link); tradutor técnico PT↔EN;
revisor de regex/SQL (explica e aponta problemas); extrator de tarefas de mensagem colada;
assistente de prompt; explicador de código legado; verificador de tom com reescrita no estilo do
usuário e caixa editável; simulador de entrevista (chat com feedback, qualquer tema); sentimento
de reviews; estrutura de apresentação/pitch; correção gramatical PT-BR com campo "objetivo".

### Busca inteligente no Início (depois das ferramentas)

1. Camada local: embeddings locais (sentence-transformers ou alternativa mais leve) das
   ferramentas e snippets, comparados no DuckDB (tabela `embeddings`; `list_cosine_similarity` ou
   `vss`, via `ctx.app.db.load_vss()`). Resolve os casos óbvios sem custo.
2. DeepSeek (Flash) quando a confiança for baixa ou a frase pedir configuração (ex.: "mp4 pra
   mp3"): recebe nome, descrição, `output_types` e `params` dos manifestos e devolve JSON
   `{ferramenta, parametros}`; o app abre com `window.open_tool(id, params)`.
3. Sem ferramenta adequada: dizer explicitamente e oferecer **"Planejar ferramenta"**, que gera uma
   mini-spec (nome, função, entrada/saída, categoria) para copiar e colar no Claude.

Pontos de partida: `core/search.py`, `ui/home.py`. A chamada à IA só acontece por ação do usuário.

### Fase 2 (não iniciar antes de várias ferramentas validadas)

Interconexão entre ferramentas: botão "Sugerir próximo passo" no resultado; a IA (V4-Pro) decide a
partir de `output_types` e descrições, sem mapa fixo no código; sugestão sempre clicável, nunca
automática.

### Fora do escopo

Formatador de JSON, cliente de API, monitor de site.

## 5. Segurança

- Segredos só em `.env`/banco cifrado; nunca em log ou git. Se vazar, revogar e só depois limpar o
  histórico.
- Revisão por um agente revisor antes de publicar; push protection no GitHub; gitleaks no
  pre-commit.
- Cadeia de suprimentos: versões fixadas com hash, quarentena de versões recentes, `pip-audit`.
- Temporários apagados após o uso; staging limpo por prazo.
- Comandos externos só por clique, mostrando o comando.
- URLs monitoradas ficam no banco local, nunca no código.

## 6. Modelo por ferramenta (`ai_model` no manifesto)

| `flash` (custo e velocidade) | `pro` (qualidade do raciocínio) |
|---|---|
| resumo de PDF, tradutor, extrator de tarefas, dados fake, sentimento, correção gramatical, pitch, diagrama, assistente de prompt, tom, roteamento da busca | revisão de comando dos Snippets, revisor de regex/SQL, explicador de código legado, simulador de entrevista, sugestão de próximo passo |

Nomes conferidos na documentação oficial em 03/12/2026: o plano falava em "V4-Flash", mas o nome
`deepseek-v4-flash` foi aposentado em 10/09/2026 (redirecionado temporariamente para o V4.1-Flash);
o nome atual da linha Flash é `deepseek-flash`. A Pro continua `deepseek-v4-pro`. Assistente de
prompt e tom não constavam na divisão original e ficam em `flash`.

## 7. Definição de pronto de uma ferramenta

1. Pasta autocontida, `tool.toml`, `README.md` próprio, extras em `requirements.txt` com `==`.
2. Testes (pytest, pytest-qt quando houver tela): caminho feliz e ao menos um erro/borda; APIs
   externas sempre simuladas.
3. `ruff check` limpo; CI (lint, testes, pip-audit) passando.
4. Teste manual pela interface: abre sem erro, caso real, dependência pesada só carrega ao abrir,
   sem vazamento visível de memória.
5. Saídas em arquivo passam pelo staging e têm Salvar.

## 8. Divisão sugerida entre agentes

| Pacote | Conteúdo |
|---|---|
| A. Imagem | paleta, imagem em lote, favicons, QR Wi-Fi/vCard/PIX |
| B. Documentos | PDF, metadados, diff, OCR |
| C. Mídia pesada | transcrição, conversor/compactador (processo separado; ffmpeg) |
| D. Dev | snippets com terminal (revisor de comando), diagrama, tokens de design, painel de status |
| E. IA texto | resumo, tradutor, tarefas, gramática, tom, prompt |
| F. IA análise | dados fake, regex/SQL, código legado, entrevista, sentimento, pitch |
| G. Depois de A–F | busca inteligente |
| Final | integração (`scripts/lock.ps1`, build, README), revisão de segurança |

Cada agente altera apenas as pastas das suas ferramentas.

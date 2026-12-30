# Featherbox

Canivete suíço de ferramentas para Windows 11, em português: **leve ao abrir, local e sem
persistência por padrão**. Cada ferramenta é um módulo independente, carregado só quando você abre.

Projeto pessoal e de portfólio, sob licença MIT. O que mudou nesta versão está nas
[notas da 0.3.2](docs/NOTAS-0.3.2.md).

## Baixar e instalar (2 minutos)

1. Baixe o instalador: **[Featherbox-Setup.exe](https://github.com/JonasaAugusto/multitool/releases/latest/download/Featherbox-Setup.exe)** (147 MB). O link sempre aponta para a versão mais recente; as anteriores ficam em [Releases](https://github.com/JonasaAugusto/multitool/releases).
2. Dê dois cliques no arquivo baixado.
   - Se aparecer o aviso azul do Windows ("O Windows protegeu o computador"), clique em **Mais informações → Executar assim mesmo**, se você confia neste projeto. O aviso aparece porque o instalador não tem certificado digital pago.
3. Pronto. O app fica no Menu Iniciar e na Área de Trabalho. Na primeira abertura, você escolhe se o app pede uma senha ou abre sem senha; dá para mudar depois em Configurações.

Não precisa de administrador: o app é instalado só para o seu usuário, em `%LOCALAPPDATA%\Programs\Featherbox`. Os seus
dados ficam em outra pasta, `%LOCALAPPDATA%\Featherbox`, e **desinstalar não os apaga**. Para desinstalar, use
*Configurações do Windows → Aplicativos → Featherbox*.

Já usa a pasta antiga, sem instalador? Veja [como passar para o instalado](#passar-da-pasta-antiga-para-o-instalado).

> Requisito: Windows 11 e cerca de 1,5 GB livres para instalar ou atualizar; depois, o programa ocupa cerca de 490 MB.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/inicio-escuro.png">
  <img src="docs/imagens/inicio-claro.png" alt="Tela inicial com a busca por “vídeo” e sete ferramentas encontradas">
</picture>

<details>
<summary>Mais telas: cofre, tarja, ata, renomear, conversor, JWT e comparador</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/cofre-escuro.png">
  <img src="docs/imagens/cofre-claro.png" alt="Cofre de senhas aberto, com quatro itens inventados e a senha oculta">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/tarja-escuro.png">
  <img src="docs/imagens/tarja-claro.png" alt="Print com o número do cartão coberto por uma tarja preta">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/ata-escuro.png">
  <img src="docs/imagens/ata-claro.png" alt="Ata com uma decisão, uma tarefa e uma pendência, cada uma com o horário e o trecho">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/renomear-escuro.png">
  <img src="docs/imagens/renomear-claro.png" alt="Prévia de cinco arquivos com o nome atual e o novo">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/conversor-de-dados-escuro.png">
  <img src="docs/imagens/conversor-de-dados-claro.png" alt="Lista em JSON convertida para YAML">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leitor-de-jwt-escuro.png">
  <img src="docs/imagens/leitor-de-jwt-claro.png" alt="Conteúdo de um token, com o aviso de que a assinatura não foi verificada">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/comparador-escuro.png">
  <img src="docs/imagens/comparador-claro.png" alt="Dois trechos de código lado a lado, com as linhas alteradas em destaque">
</picture>

</details>

As imagens usam só dados inventados, inclusive a resposta da IA na ata, e são geradas por
`python scripts/gerar_capturas.py`.

## Funcionalidades

### Base

- Barra lateral por categorias, que expande (ícone e nome) ou recolhe (só ícone).
- Início com todas as ferramentas e [busca inteligente](#busca-inteligente).
- **Lixeira**: nada do que o app gera é permanente. O arquivo vai para uma área temporária; use
  **Salvar** (diálogo nativo) para ficar com ele. Os não salvos aparecem na Lixeira, com contador,
  **Visualizar**, **Restaurar** (promove a salvo, perguntando o destino) e Excluir, e são apagados
  após o prazo configurado.
- **Bandeja do sistema**: ao clicar no X você escolhe entre ocultar ou sair; o ícone sinaliza
  serviços ligados. O app não inicia com o Windows.
- **Atualização automática**: ao abrir e a cada 12 horas, o app procura uma versão nova. O aviso mostra o resumo do que
  mudou, com **Atualizar agora**, que baixa, instala e reabre o app, e **Depois**. [Como funciona e como desligar](#atualização-automática).
- **Chaves e tokens**: as chaves de IA e o acesso ao Google num arquivo SQLite cifrado. [Detalhes](#chaves-e-tokens).
- Configurações guardadas no DuckDB; temas Fluent e Material, claro e escuro.
- Backup cifrado no Google Drive ou em arquivo.

### Ferramentas (45)

"Precisa de" lista o que não vem com o app. **DeepSeek** significa chave própria, internet e envio
do conteúdo à DeepSeek, sempre depois de você ver o texto exato e clicar. Cada pasta em `featherbox/tools/` tem o seu README com
formatos, limites e privacidade.

#### Segurança

| Ferramenta | O que faz | Precisa de |
|---|---|---|
| Cofre de senhas | guarda senhas cifradas com uma senha-mestra, gera senhas e copia fora do histórico do Windows; bloqueia-se sozinho | nada |
| Senha vazada | diz se uma senha aparece em vazamentos conhecidos; envia só os 5 primeiros caracteres do hash dela | internet |
| Criptografar arquivos | protege arquivos e pastas com senha, no formato aberto [age](https://age-encryption.org) | nada |
| Limpar metadados | cria cópias de fotos, PDF, Office, áudio e vídeo sem autor, local e datas, e mostra o que restou | ffmpeg (só áudio e vídeo) |
| Link suspeito | procura indícios de golpe em um link ou e-mail `.eml`, sem abrir nada | nada; DeepSeek só para a segunda opinião |

**Senha perdida não tem recuperação**, nem a do cofre nem a de um arquivo criptografado. Cada uma tem
limites: não encontrar uma senha vazada nem indício de golpe não prova que está tudo bem, e a limpeza
não tira tudo nem muda o que aparece na foto.

#### Mídia

| Ferramenta | O que faz | Precisa de |
|---|---|---|
| Transcrição de áudio | texto, SRT e VTT de áudio ou vídeo com Whisper large-v3 local | ffmpeg; modelo de ~2,9 GB baixado por botão; GPU NVIDIA opcional |
| Conversor e compactador | áudio, vídeo, imagens e documentos | ffmpeg (só áudio e vídeo) |
| Cortar vídeo | tira um trecho, sem recodificar quando dá, e mostra antes onde o corte cai | ffmpeg |
| Queimar legenda no vídeo | grava SRT, VTT, ASS ou SSA na imagem, com prévia | ffmpeg com libass |
| Reduzir ruído | diminui o ruído de fundo de uma fala, em áudio ou vídeo; pode alterar a voz, por isso dá para ouvir um trecho antes | ffmpeg; modelo de 10 MB, opcional, baixado por botão |
| Aumentar resolução | imagem 2 ou 4 vezes maior; a IA inventa os detalhes que faltam | modelo de 5 ou 64 MB baixado por botão; placa de vídeo opcional, com complemento de 24 MB |
| Baixar do YouTube | vídeo (MP4) ou só o áudio (MP3) a partir do link; com um clique, manda o som para a transcrição, feita neste computador | internet; ffmpeg; Deno ou Node.js; para transcrever, o modelo da transcrição |
| Extrator de texto (OCR) | texto de fotos, prints e digitalizações, sem internet; a pedido, corrige erros de leitura ou separa em campos, com cada mudança para aceitar | nada; DeepSeek só para corrigir e separar |
| Print com anotações | captura a tela e anota com setas, textos e formas; a tarja apaga os pixels cobertos na imagem salva | nada |
| Extrator de metadados | EXIF de fotos, metadados de PDF e áudio | nada |
| Paleta de cores | cores principais de uma imagem, em hexadecimal | nada |
| Imagens em lote | recorte, tamanho, marca d'água e formato; também tira ou troca o fundo e recorta no assunto, neste computador | nada; modelo de 5 ou 176 MB, baixado por botão, só para o fundo e o assunto; placa de vídeo opcional |
| Favicons e ícones | conjunto completo de ícones e o trecho HTML | nada |

#### Dev

| Ferramenta | O que faz | Precisa de |
|---|---|---|
| Ping / Uptime | chama serviços periodicamente, com sinal na bandeja | internet |
| Painel de status | situação dos seus projetos num só lugar | internet |
| Snippets | comandos e trechos com busca e terminal embutido; regras locais apontam risco, mesmo que a IA diga que é seguro; gera um comando a partir de uma descrição, sem executar | DeepSeek para gerar e para a revisão (sem ela, exige confirmação extra) |
| Comparador de diff | texto, JSON e imagens lado a lado; opcional: explicar o diff e sugerir a mensagem de commit | nada; DeepSeek só para explicar |
| Conversor de dados | JSON, YAML, TOML, CSV e XML entre si; mostra antes de salvar o que se perde | nada |
| Leitor de JWT | mostra o que está escrito no token e, à parte, confere a assinatura com a sua chave: ler não prova que é verdadeiro | nada |
| Tokens e custo de IA | conta os tokens de um texto e estima o custo em dólar por modelo, com fonte e data do preço | nada para estimar; vocabulário de 6 a 10 MB, opcional, para a contagem exata; internet só para baixá-lo ou atualizar preços, por clique |
| Diagrama de projeto | Mermaid das pastas, respeitando o `.gitignore`, da arquitetura provável pelos nomes dos arquivos ou de uma descrição | nada para as pastas; DeepSeek nos outros dois |
| Paleta de um site | cores e fontes do HTML/CSS de uma página pública; diz qual parece ser o fundo, o texto e o destaque, e por quê | internet |
| Dados fake via chat | a IA define os campos e o computador gera até 10.000 registros; a mesma semente repete o resultado | DeepSeek; nada para gerar de novo com um esquema salvo |
| Revisor de regex e SQL | explica e aponta problemas; testa a regex com os seus exemplos e um limite de tempo; nunca executa SQL | DeepSeek; nada para testar uma regex |
| Explicador de código legado | explicação linha a linha, em blocos, com perguntas de seguimento | DeepSeek |

#### Produtividade

| Ferramenta | O que faz | Precisa de |
|---|---|---|
| Gerador de QR Code | links e textos em PNG ou SVG | nada |
| QR de Wi-Fi, vCard e PIX | um a um ou em lote por CSV (PIX estático) | nada |
| Espaço em disco | mostra as pastas e os arquivos que mais ocupam; não apaga nem altera nada | nada |
| Renomear em lote | nomes novos por regras ou com sugestões da IA, com prévia e desfazer | nada; DeepSeek só para as sugestões |
| Ata de reunião | gravação ou transcrição vira ata, com a fala e o horário de cada decisão; o áudio não é enviado | DeepSeek; para áudio, ffmpeg e o mesmo modelo da transcrição |
| Dividir e juntar PDF | separa páginas e junta arquivos | nada |
| Resumidor de PDF ou link | lê o documento inteiro, com OCR a pedido, resume por partes e responde a perguntas; procura cada trecho citado na página indicada | DeepSeek; nada para ler e reconhecer o texto |
| Tradutor técnico PT↔EN | não envia código, links e variáveis, e avisa o que não voltou igual; glossário próprio e textos longos | DeepSeek |
| Extrator de tarefas | mensagem vira lista de afazeres, com o trecho de origem de cada um; exporta também para calendário (.ics) | DeepSeek |
| Assistente de prompt | reescreve seu pedido como prompt, ajusta em ciclos e compara as versões | DeepSeek |
| Verificador de tom | analisa e reescreve no seu estilo; avisa quando a citação não está na mensagem ou um dado mudou | DeepSeek |
| Corretor PT-BR | ortografia e gramática, com cada mudança para aceitar ou recusar; o que pode apagar conteúdo espera a sua decisão | DeepSeek |
| Simulador de entrevista | perguntas, feedback e nota por critério, com o trecho que a justifica; dá para responder falando, e o som não sai do computador | DeepSeek; para falar, microfone e os modelos de voz (1 MB e 2,9 GB, este o mesmo da transcrição) |
| Sentimento de reviews | pontos positivos e negativos de texto colado ou CSV, em lotes; aponta o que ficou sem classificação | DeepSeek |
| Estrutura de pitch | sugestão de slides a partir de notas ou de um README, em Markdown ou PPTX | DeepSeek; nada para gerar o PPTX de um Markdown pronto |

Nas ferramentas com DeepSeek, senhas, tokens, CPF, e-mail e outros formatos conhecidos são trocados por
marcadores antes do envio, mas **a máscara não reconhece tudo**: nomes e endereços passam. Leia a prévia.
Na revisão de comandos dos Snippets e de uma regex, CPF, CNPJ, e-mail e telefone também são trocados; quando
isso pode mudar o sentido, a tela avisa e você escolhe. CEP, cartão e chave Pix ficam como estão nessas duas.
**Citação conferida** quer dizer que o trecho está no original, não que a IA o entendeu nem que nada faltou.
Os avisos também não pegam todo erro, e **a qualidade das respostas não foi medida com a IA real**.

ffmpeg não acompanha o app: `winget install --id Gyan.FFmpeg -e`.

## Estado e verificação

Versão 0.3.2, usada até agora em um único computador de desenvolvimento, com Windows 11. Verificação completa de 24/12/2026, feita na 0.3.0:

| Verificado de verdade | Como |
|---|---|
| `pip-audit` nos dois locks | nenhuma vulnerabilidade; uma exceção justificada, em função do Pillow que o app não usa |
| Testes automatizados, num só commit | mais de 12 mil, sem falhas; os poucos pulados pedem um modelo de IA ou outro sistema |
| Exportação | as 45 ferramentas funcionam fora do Featherbox, em ambiente limpo, com e sem tela |
| Executável, em três rodadas seguidas | autoteste: abre as 45 telas; OCR, conversões, PDF, QR PIX, Lixeira, backup, temas e as ferramentas que usam processo separado |
| Modelos locais no executável | transcrição large-v3 na CPU, detector de voz, ruído, ampliação e fundo, com voz sintética e imagens geradas |
| Instalador e atualização, com os executáveis de verdade | duas versões, um servidor local e dados inventados: download cortado, trocado ou com assinatura errada, app e instalador encerrados no meio, tarefa em andamento e versão que não abre; nenhum registro perdido |
| Passagem da 0.1.0 para o app instalado, e volta | perfil inventado com 340 registros, Lixeira, ajustes e chaves |
| ffmpeg | testes automatizados com vídeos e sons gerados |
| HTTPS pelo repositório do Windows | em 04/12/2026: sites públicos, certificados inválidos recusados e autoridade de teste local |

| Testado **somente com simulação** (mock ou servidor local) |
|---|
| Todas as chamadas à **DeepSeek**. Nenhuma chave real foi usada; a qualidade das respostas não foi avaliada. |
| **Atualização pelo GitHub**: a procura e o download foram feitos num servidor local. |
| **Google Drive**: autorização, envio, restauração e revogação. Nunca conectado a uma conta real. |
| Microfone, som, captura de tela e área de transferência do Windows. |
| Vídeo real do **YouTube** até a transcrição. |
| Transcrição em **GPU NVIDIA** e o download do cuBLAS. |

| Depende de uma pessoa, e **ainda não foi feito** |
|---|
| Uso manual de cada tela, leitor de tela e tema Material no dia a dia. |
| Cofre: histórico (Win+V) e nuvem da área de transferência, bloqueio e suspensão reais do Windows. |
| Print em monitores reais, com escala de 100% e 150%. |
| OneDrive: espaço em disco e renomear numa pasta sincronizada. |
| Fotos, vídeos e gravações reais, de celular ou de reunião; PDF digitalizado; a avaliação de quem ouve e vê. |
| Arquivos gerados abertos no Office, no Adobe, no Google Agenda e no Outlook; `.eml` reais. |
| Janela do instalador, aviso de versão nova e notificação da bandeja numa tela real. |
| Computador sem Python instalado e rede com antivírus que inspeciona HTTPS. |

## Limitações

- Só Windows. O programa ocupa cerca de **490 MB** (OpenCV, CTranslate2, Qt, DuckDB e vss, ONNX Runtime) e **não tem
  certificado digital do Windows**: o SmartScreen ou o antivírus podem avisar.
- Só o app instalado se atualiza sozinho. A pasta portátil e o código-fonte, não.
- Um item apagado pode continuar, cifrado, nas cópias feitas antes de cada versão, até a segunda atualização seguinte.
- Ao abrir, o app usa cerca de **145 MB** de memória (conjunto de trabalho; 77 MB privados), e a
  janela aparece em cerca de 1,1 s no computador de teste, com o disco já aquecido. Depois de abrir muitas ferramentas, o
  consumo sobe para algumas centenas de MB e só volta ao reiniciar; OCR, conversões e transcrição
  rodam em processo separado.
- A transcrição com large-v3 na CPU precisa de alguns GB de RAM livres e é lenta em áudios longos.
- O conversor leva texto e estrutura dos documentos, não o leiaute; o OCR não aceita PDF direto: para
  isso, use o Resumidor, que reconhece as páginas digitalizadas.
- PIX: apenas código estático, sem consulta ao banco. Confira antes de divulgar.
- Resumidor de link e paleta de site ignoram proxies do sistema, por segurança.
- A análise de risco dos Snippets e as respostas de IA podem errar.
- "Sugerir próximo passo" (encadear ferramentas) ainda não existe.

## Atualização automática

- **O que faz.** **Atualizar agora** baixa o instalador, confere, fecha o app, instala e o abre de novo. Com uma tarefa
  em andamento, espera ela terminar. Texto digitado e não salvo se perde, e o aviso diz isso. **Depois** fecha o aviso até a
  próxima procura.
- **O que confere.** A assinatura deste projeto, com a chave pública que vem dentro do app, o tamanho e o SHA-256. Nunca
  instala uma versão mais antiga. Se a nova não passar na conferência do instalador, a atual continua.
- **Como desligar.** Em **Configurações → Atualizações**, desmarque **Procurar atualizações sozinho**. O botão **Procurar
  atualizações** continua funcionando.
- **O que o GitHub vê.** O acesso, como em qualquer site: seu endereço IP e o horário. Nada seu é enviado.
- **Cópia antes de cada versão nova.** Antes de abrir os dados, a versão nova copia o banco, o arquivo de chaves e a chave de
  dados para `%LOCALAPPDATA%\Featherbox\copias` e confere a cópia. Ficam as duas últimas. A Lixeira não entra.

**Para voltar a uma versão anterior**, saia do app, desinstale a atual e instale a outra pelas
[Releases](https://github.com/JonasaAugusto/multitool/releases). Se os dados precisarem voltar também, com o app fechado,
copie os arquivos de `copias\antes-da-VERSÃO-DATA` por cima dos da pasta de dados; se nela houver um `.wal` ou `-journal`
que não está na cópia, apague-o antes. O que foi feito depois da cópia se perde.

## Passar da pasta antiga para o instalado

1. Em **Configurações**, exporte um backup para arquivo. Depois feche o app em **Sair do Featherbox**.
2. Copie a pasta `%LOCALAPPDATA%\Featherbox` para outro lugar.
3. Se houver um arquivo `.env` ao lado do `Featherbox.exe` antigo, copie-o para `%LOCALAPPDATA%\Featherbox`: o app instalado não
   olha a pasta antiga.
4. [Instale](#baixar-e-instalar-2-minutos). A versão nova usa os mesmos dados, e o atalho da Área de Trabalho passa a abri-la.

**Para voltar à versão antiga**, saia da nova e abra a antiga. Registros, ajustes e Lixeira continuam lá, inclusive o que
você mudou na nova. Mas a antiga não conhece o arquivo de chaves: **a chave da DeepSeek, a conexão com o Google e a senha de
recuperação precisam ser postas de novo**. Para ter também isso de volta, troque a pasta `%LOCALAPPDATA%\Featherbox` pela cópia,
com o app fechado; o que foi feito depois dela se perde.

A cópia só abre no mesmo usuário do mesmo computador. O backup em arquivo abre em outro, mas não leva as chaves, a conexão
com o Google nem a Lixeira.

## Como rodar

Requisitos: Windows 11, Python 3.12 e, de preferência, [uv](https://docs.astral.sh/uv/).

```powershell
.\scripts\setup.ps1                          # cria .venv e instala o lock (com hashes)
.\.venv\Scripts\python.exe -m featherbox     # abre o app
```

Opcional: em vez de usar a tela, copie `.env.example` para `.env` com a chave da DeepSeek e o cliente do Google.

```powershell
.\.venv\Scripts\python.exe -m pytest         # testes
.\.venv\Scripts\python.exe -m ruff check .   # lint
.\scripts\build.ps1                          # dist\Featherbox\Featherbox.exe + licenças + autoteste
.\scripts\lock.ps1                           # após adicionar dependências; depois setup.ps1 e:
.\.venv\Scripts\python.exe scripts\gerar_avisos.py   # atualiza o THIRD-PARTY-NOTICES.md
.\.venv\Scripts\python.exe scripts\gerar_capturas.py   # refaz docs\imagens, sem abrir janela na tela
.\.venv\Scripts\pre-commit.exe install       # ruff e gitleaks antes de cada commit
```

Para testar sem tocar nos seus dados, defina `FEATHERBOX_DATA_DIR` com uma pasta qualquer. Os dados
ficam em `%LOCALAPPDATA%\Featherbox`.

O autoteste (`python -m featherbox --autoteste <pasta>`) também exercita modelos reais, sem baixar
nada, se você definir `FEATHERBOX_TESTE_MODELO` (pasta do modelo da busca) e
`FEATHERBOX_TEST_WHISPER_MODEL` com `FEATHERBOX_TEST_WHISPER_AUDIO`.

## Levar uma ferramenta para outro projeto

```powershell
.\.venv\Scripts\python.exe -m featherbox exportar qr_code C:\destino\pasta-nova
```

A pasta criada funciona sem o Featherbox: traz a ferramenta, só as partes usadas do
`featherbox_kit`, os requisitos, as licenças e um README com exemplo. A lógica e a linha de comando
dispensam o PySide6, a tela é opcional e, nas ferramentas com IA, dá para usar outro fornecedor.

Vale para as 45; o nome é o da pasta em `featherbox/tools/`. Na pasta exportada, com o
`requirements.txt` instalado (e o `requirements-tela.txt`, para a tela):

```powershell
python -m qr_code.cli "https://example.com" --saida qr.png
```

Nas ferramentas com IA, a linha de comando mostra o que vai sair e pergunta antes de enviar. Em script, use
`--sim`; sem ele e sem ninguém para responder, nada é enviado.

Ferramentas com dados salvos, como o ping, o painel de status e os snippets, não usam o banco do
Featherbox. A tela guarda tudo só na memória ou, com `--dados`, num arquivo JSON **sem cifra**:

```powershell
python -m ping.ui --dados enderecos.json
```

A exceção é o cofre de senhas: nesse arquivo, os itens dele já entram cifrados com a senha-mestra.

O comando `exportar` roda pelo repositório, não pelo executável. Com o projeto instalado no
ambiente, `featherbox` faz o mesmo no console, e `featherbox-app` abre o app sem console
(`--help` mostra a ajuda, sem abrir o app).

## Arquitetura

```
featherbox/
  app.py            ciclo de vida: janela, bandeja, instância única, saída com backup
  core/             sem Qt: banco, criptografia, configurações, staging, registro, contexto
  services/         DeepSeek, Google Drive e backup (importados sob demanda)
  ui/               casca do app
  tools/<id>/       uma pasta por ferramenta: tool.toml, tela, lógica, testes, README
featherbox_kit/     base independente do app: IA, dados, rede, programas externos, OCR, transcrição e telas
```

### Memória mínima por carregamento preguiçoso

No início existem apenas a casca e a Home. O registro lê só os arquivos `tool.toml`; o código da
ferramenta (e suas bibliotecas) é importado no primeiro clique. Bibliotecas do Google, httpx, os
motores de OCR, PDF, imagem e transcrição e o tema Material também só carregam quando usados, e
testes automatizados garantem isso. DuckDB roda embarcado, com uma thread e limite de 128 MB; não
há servidor.

### Registro de ferramentas

Descoberta automática, sem editar arquivos centrais: veja
[docs/NOVA-FERRAMENTA.md](docs/NOVA-FERRAMENTA.md). Uma ferramenta com manifesto inválido é
ignorada sem derrubar o app. Dependências de cada uma viram extras no `pyproject.toml`
(`pip install .[qr_code]`).

## Stack e por quê

| Escolha | Motivo |
|---|---|
| Python + PySide6 (Essentials) | interface nativa sem navegador embutido; LGPL |
| QSS próprio + qt-material | visual Fluent e Material com licenças compatíveis com MIT |
| DuckDB (+ vss) | banco embarcado, um arquivo, similaridade vetorial para a busca |
| SQLite | chaves e tokens num arquivo próprio, separado dos dados |
| cryptography (Fernet, scrypt, Argon2id, ChaCha20-Poly1305) + DPAPI | cifragem em repouso, backup portátil, cofre e arquivos |
| qasync + httpx | chamadas de rede sem travar a interface |
| truststore | HTTPS verificado pelo repositório de certificados do Windows |
| APScheduler | agendamento do ping |
| pydantic / pydantic-settings, loguru | configuração tipada e log com rotação |
| PyInstaller + NSIS | programa sem Python instalado; instalador por usuário |
| pytest + pytest-qt, ruff, pre-commit, pip-audit | qualidade e cadeia de suprimentos |

## Licenças

O código é [MIT](LICENSE). Dependências mantêm as próprias licenças, listadas em
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Destaques: PySide6/Qt (LGPL-3.0) e GEOS
(LGPL-2.1) vão como bibliotecas separadas, e **quem distribuir o executável precisa oferecer o
código-fonte delas junto**; há componentes Intel proprietários porém redistribuíveis; bibliotecas
NVIDIA e o FFmpeg não são distribuídos. PySide6-Fluent-Widgets (GPLv3) e PyMuPDF (AGPL) não são
usados.

## Segurança

| Tema | Decisão |
|---|---|
| Dados em repouso | dados das ferramentas e nomes de arquivos da Lixeira são cifrados com Fernet antes de ir ao DuckDB; chaves e tokens, antes de ir ao SQLite. Preferências comuns (tema, prazos) não são cifradas. |
| Onde fica a chave | aleatória, em `%LOCALAPPDATA%\Featherbox\chave-dados.dpapi`, protegida pela **DPAPI** do Windows (só o mesmo usuário na mesma máquina a abre). Se ela sumir, for de outro perfil ou não puder ser aberta, o app avisa e não muda nada. |
| Limites | não protege contra programas rodando como o seu usuário. Arquivos no staging ficam em claro até serem salvos, excluídos ou expirarem. |
| Cofre de senhas | cifra própria, por cima da do banco: Argon2id e ChaCha20-Poly1305. Sem a senha-mestra, nem o banco nem o backup mostram os itens. Não protege de um programa malicioso enquanto está aberto. |
| Senha do app | opcional, escolhida na 1ª abertura. Fecha a janela para quem usa o mesmo Windows; **não cifra os dados** (a chave da DPAPI já faz isso), então esquecê-la não custa os dados — o código de recuperação só libera criar outra. Fica neste computador e não entra no backup. |
| Chaves de API | são suas e ficam [cifradas neste computador](#chaves-e-tokens); não vão para log, git nem backup. |
| Atualização | só instala o que foi assinado com a chave deste projeto; a chave privada nunca fica no repositório nem no app. |
| HTTPS | sempre verificado, pelo repositório de certificados do Windows (inclui a autoridade de antivírus ou proxy que você já tenha instalada). |
| IA | única API de IA: DeepSeek, e só quando você aciona. Nunca em segundo plano. |
| Logs | rotação, sem despejo de variáveis e com filtro de tokens e chaves. |
| Cadeia de suprimentos | versões fixadas com hash, quarentena de pacotes recém-publicados no lock, ações do CI fixadas por commit, `pip-audit` no CI, modelos baixados com revisão e SHA-256 fixos. |
| Temporários | intermediários apagados ao fim da operação e na inicialização; Lixeira com prazo. |
| Execução de comandos | nunca automática; ferramentas que executam comandos mostram o comando e esperam o clique. |

Antes de publicar: ative a proteção de push (secret scanning) no GitHub e rode o pre-commit. Se uma
chave vazar, **revogue-a primeiro** e só depois limpe o histórico.

### Chaves e tokens

Em **Configurações → Chaves e tokens** ficam as chaves de DeepSeek, OpenAI, Anthropic, Gemini e OpenRouter, o cliente do
Google e outras que você quiser guardar. Hoje o app usa a da DeepSeek e o cliente do Google; as demais ficam só guardadas.

- **Onde.** Em `%LOCALAPPDATA%\Featherbox\chaves.sqlite3`, cifradas com a mesma chave protegida pelo Windows. As que uma versão
  antiga guardava no DuckDB são levadas para lá na primeira abertura.
- **Qual vale.** A guardada no app; depois, a variável de ambiente, o `.env` da pasta de dados e o `.env` ao lado do programa.
- **Importar do .env** leva os valores para o app, sem mudar o arquivo. O `.env` não é cifrado: depois de importar, apague dele
  o que não precisar.
- **Fora do backup.** Nenhuma chave nem token vai para o Google Drive ou para o backup em arquivo. Em outro computador,
  cadastre-os de novo.

## IA (DeepSeek)

Um único cliente (`services/deepseek.py`). Cada ferramenta declara no manifesto se usa a linha
**Flash** (`deepseek-flash`, tarefas leves) ou **Pro** (`deepseek-v4-pro`, quando a qualidade do
raciocínio pesa, como revisão de comandos e de SQL). Nomes conferidos na documentação oficial em
03/12/2026; `deepseek-v4-flash` foi aposentado e não é usado.

## Busca inteligente

A caixa do Início aceita frases ("transcrever áudio", "mp4 pra mp3") e trabalha em duas camadas.

1. **Local, sem custo e sem rede.** Digitar filtra ferramentas e snippets. Com o modelo opcional
   [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) (MIT, ONNX em 8
   bits, cerca de 123 MB), a busca entende o significado; os vetores são comparados no DuckDB, com
   o índice da extensão vss quando disponível. O modelo só é baixado pelo botão, com revisão e
   SHA-256 fixos; sem ele, a busca é textual. Nada pesado carrega na inicialização, e o modelo sai
   da memória depois de alguns minutos sem uso. Com ele carregado, o conjunto de trabalho cresce
   cerca de 200 MB (a memória privada, mais de 500 MB) e parte só volta ao reiniciar o app.
2. **DeepSeek Flash**, só em Enter ou Buscar, quando a camada local não tem certeza ou a frase pede
   configuração. Vão a frase e os manifestos das ferramentas, nunca snippets ou arquivos. A
   resposta é validada contra o `[params]` de cada ferramenta e apenas preenche campos.

Se nada servir, **Planejar ferramenta** gera uma mini-especificação para copiar. A busca nunca
executa comandos: um snippet encontrado só abre a ferramenta com o filtro preenchido.

## Backup

- Google Drive via OAuth (loopback + PKCE), **somente `drive.file`**: o app só vê o que criou.
- Pasta visível **Featherbox Backup**, um único zip atualizado pelo mesmo ID.
- Disparado ao confirmar uma mudança e no fechamento real (com prazo; dá para sair sem esperar).
- Cifrado com a sua **senha de recuperação** (scrypt). Em vez de copiar o arquivo do banco, o app
  exporta preferências e dados e os cifra de novo: assim o backup abre em outro computador e **não
  contém chaves nem tokens**. Sem a senha, não há recuperação.
- Token e cliente do Google cifrados em `chaves.sqlite3`; o cliente também pode vir do `.env`.

Passo a passo no Google Cloud e restauração em PC novo:
[docs/BACKUP-GOOGLE.md](docs/BACKUP-GOOGLE.md).

## Licença

[MIT](LICENSE) © 2026 Jonas Augusto.

# Featherbox 0.3.0

Agora com instalador e atualização automática: o app avisa quando há versão nova.
De 29 para 45 ferramentas, entre elas cofre de senhas, tarja em prints e ata de reunião.
Chaves de IA e tokens passam para um arquivo SQLite cifrado, separado dos outros dados.

## Instalador, atualização e chaves

A versão anterior em uso era a 0.1.0. A 0.2.0 nunca foi publicada; o que ela traria está aqui.

- **Instalador:** para o seu usuário, sem administrador. Seus dados ficam fora da pasta do programa.
- **Atualização automática:** o app procura versão nova ao abrir e a cada 12 horas. O aviso tem **Atualizar agora** e
  **Depois**, e só instala com o seu clique. Se houver uma tarefa em andamento, espera ela terminar.
- **Conferência:** só instala o que tem a assinatura deste projeto e o tamanho e o hash esperados. Se a versão nova não
  abrir na conferência do instalador, a atual continua.
- **Como desligar:** em **Configurações → Atualizações**, desmarque **Procurar atualizações sozinho**. A procura
  é um acesso ao GitHub, que vê o seu endereço IP e o horário. Nada seu é enviado.
- **Cópia antes de cada versão nova:** banco, chaves e a chave de dados são copiados e conferidos antes de a versão nova
  abri-los. Ficam as duas últimas cópias.
- **Chaves e tokens:** DeepSeek, OpenAI, Anthropic, Gemini, OpenRouter, cliente do Google e outras chaves, num só lugar
  das Configurações, guardadas cifradas em `chaves.sqlite3`. As que já estavam no app são levadas para lá na primeira
  abertura. Hoje o app só usa a da DeepSeek e o cliente do Google; as outras ficam só guardadas.

## Ferramentas novas

**Segurança**

- **Cofre de senhas:** guarda senhas cifradas com uma senha-mestra e se bloqueia sozinho.
- **Senha vazada:** diz se uma senha aparece em vazamentos conhecidos, sem enviá-la.
- **Criptografar arquivos:** protege arquivos e pastas com senha, no formato aberto age.
- **Limpar metadados:** cria cópias de fotos, PDF, Office, áudio e vídeo sem autor, local e datas.
- **Link suspeito:** procura indícios de golpe em um link ou e-mail, sem abrir nada.

**Mídia**

- **Cortar vídeo:** tira um trecho e mostra antes onde o corte cai.
- **Queimar legenda no vídeo:** grava a legenda na imagem, com prévia.
- **Reduzir ruído:** diminui o ruído de fundo de uma fala.
- **Aumentar resolução:** deixa uma imagem 2 ou 4 vezes maior.
- **Print com anotações:** captura a tela, anota e esconde dados com tarja.

**Dev**

- **Conversor de dados:** JSON, YAML, TOML, CSV e XML, mostrando antes o que se perde.
- **Leitor de JWT:** mostra o conteúdo do token e confere a assinatura com a sua chave.
- **Tokens e custo de IA:** conta os tokens de um texto e estima o preço por modelo.

**Produtividade**

- **Espaço em disco:** mostra o que mais ocupa, sem apagar nada.
- **Renomear em lote:** nomes novos por regras ou com sugestões da IA, com prévia e desfazer.
- **Ata de reunião:** gravação ou transcrição vira ata, com o horário de cada decisão.

## O que mudou nas ferramentas que você já usava

- **Baixar do YouTube:** com um clique, manda o som para a Transcrição de áudio.
- **Extrator de texto (OCR):** a pedido, a IA corrige erros de leitura ou separa o texto em campos.
- **Imagens em lote:** tira ou troca o fundo e recorta no assunto, no seu computador.
- **Resumidor de PDF ou link:** lê o documento inteiro, inclusive digitalizado, responde a perguntas e mostra a página.
- **Simulador de entrevista:** dá para responder falando; o som não sai do computador.
- **Tradutor técnico:** glossário próprio e textos longos.
- **Extrator de tarefas:** mostra o trecho de origem de cada tarefa e exporta para o calendário.
- **Corretor PT-BR:** cada mudança pode ser aceita ou recusada.
- **Snippets:** gera um comando a partir de uma descrição, sem executar.
- **Dados fake via chat:** a IA define os campos, e o computador gera até 10.000 registros.
- **Comparador de diff:** explica a mudança e sugere a mensagem de commit.
- **Diagrama de projeto:** mostra a arquitetura provável a partir dos nomes dos arquivos.
- **Revisor de regex e SQL:** testa a regex com os seus exemplos e um limite de tempo.
- **Estrutura de pitch:** exporta em PPTX.
- Explicador de código, Verificador de tom, Assistente de prompt, Sentimento de reviews e Paleta de um site também
  mostram melhor de onde veio cada resposta e o que faltou.

**Em todas as ferramentas com IA**, a tela mostra o texto exato que vai sair e só envia depois do seu clique.

**Na linha de comando**, elas também mostram o texto e perguntam antes de enviar. Um script, em que não há ninguém para
responder, precisa da opção `--sim`; sem ela, nada é enviado.

**Levar uma ferramenta para outro projeto:** `python -m featherbox exportar qr_code pasta-nova` cria uma pasta que
funciona sem o Featherbox.

## Correções

- Correções de segurança no conversor de documentos, nos favicons, na busca com IA, na exibição de textos de arquivos e
  no terminal.
- Se o arquivo da chave dos dados sumir ou for trocado, o app avisa e não muda nada. Antes, abria vazio e podia apagar
  os arquivos da Lixeira.

## Como atualizar

Quem usa a pasta antiga, sem instalador, faz isto uma vez:

1. Em **Configurações**, defina uma senha de recuperação, se ainda não tiver, e exporte um backup para arquivo.
2. Feche o app: **X** e depois **Sair do Featherbox**.
3. Copie a pasta `%LOCALAPPDATA%\Featherbox` para outro lugar.
4. Se você usa um arquivo `.env` ao lado do `Featherbox.exe` antigo, copie-o para `%LOCALAPPDATA%\Featherbox`.
5. Baixe e abra o `Featherbox-Setup.exe`. A versão nova usa os mesmos dados.

Guarde a pasta antiga até conferir que está tudo certo. O atalho do Featherbox na Área de Trabalho passa a abrir a versão
nova. Das próximas vezes, basta **Atualizar agora**.

## Como voltar

Saia da versão nova e abra a antiga. Registros, ajustes e Lixeira continuam lá, inclusive o que
você mudou na nova. Mas a antiga não conhece o arquivo de chaves: **a chave da DeepSeek, a conexão com o Google e a senha de
recuperação precisam ser postas de novo**. Para ter também isso de volta, troque a pasta `%LOCALAPPDATA%\Featherbox` pela cópia,
com o app fechado; o que foi feito depois dela se perde.

A ida e a volta foram testadas com um perfil inventado da 0.1.0: nenhum registro se perdeu.

## Medidas

| | Versão anterior | 0.3.0 |
|---|---|---|
| Instalador | não havia | 147 MB |
| Pasta do programa | 482,9 MB | 488,6 MB |
| Ferramentas | 29 | 45 |

## Limites conhecidos

- **A IA real nunca foi usada nos testes**: a qualidade das respostas não foi medida. Confira sempre.
- **O Windows pode avisar**: o instalador não tem certificado digital pago, e o SmartScreen pode mostrar "O Windows
  protegeu o computador". Quem confia clica em **Mais informações → Executar assim mesmo**.
- Um item apagado pode continuar, cifrado, nas cópias feitas antes de cada versão, até a segunda atualização seguinte.
- **Não verificado:** o download pela internet a partir do GitHub (a atualização foi provada com um servidor
  local e dados inventados), a notificação da bandeja numa tela real, o computador sem Python e o antivírus de terceiros.
- Falta a conferência por uma pessoa: microfone, som, fotos e vídeos de celular, OneDrive e escalas de tela.
- Senha-mestra perdida não tem recuperação.
- A máscara antes do envio reconhece formatos conhecidos; nomes e endereços passam. Leia a prévia.
- O ffmpeg não acompanha o app, e os modelos de IA locais são baixados por botão.
- Ler um texto em voz alta e separar voz e instrumental **não fazem parte** desta versão.
- Só Windows 11.

## Para quem distribuir o executável

- É preciso oferecer junto o código-fonte das bibliotecas LGPL. Nesta página, ele acompanha o instalador.
- O modelo que tira o fundo das fotos (U²-Net) foi treinado com o conjunto DUTS, cuja licença não foi confirmada. Ele não
  vai no pacote, mas veja isso antes de uso comercial.
- Todas as licenças estão em [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

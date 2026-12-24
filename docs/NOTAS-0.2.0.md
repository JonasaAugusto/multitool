# Featherbox 0.2.0

> **Nunca publicada.** O conteúdo entrou nas [notas da 0.3.0](NOTAS-0.3.0.md), que valem no lugar destas.

De 29 para 45 ferramentas. As antigas continuam, várias com funções novas, e os seus dados são os mesmos.

## O que há de novo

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

1. No Featherbox que você já usa, abra **Configurações**, defina uma senha de recuperação se ainda não tiver e clique em
   **Exportar backup para arquivo**.
2. Feche o app: **X** e depois **Sair do Featherbox**.
3. Copie a pasta `%LOCALAPPDATA%\Featherbox` para outro lugar.
4. Abra a versão nova. Ela usa os mesmos dados, sem conversão.

O backup em arquivo abre em outro computador, mas não leva a chave da DeepSeek, a conexão com o Google nem a Lixeira. A
cópia da pasta leva tudo, mas só abre no mesmo usuário do mesmo computador.

## Como voltar

Feche a versão nova e abra a antiga. Ela mostra os dados que conhece, inclusive o que você editou na nova, e guarda sem
mostrar os das ferramentas novas, como o cofre. Eles reaparecem quando você voltar à 0.2.0.

Se algo der errado, feche o app e troque a pasta `%LOCALAPPDATA%\Featherbox` pela cópia. O que foi feito depois da cópia
se perde.

A ida e a volta foram testadas com perfis inventados, também com o app encerrado no meio. Nenhum registro se perdeu.

## Medidas

| | Versão anterior | 0.2.0 |
|---|---|---|
| Pasta do executável | 482,9 MB | 488,5 MB |
| Abertura, até a janela aparecer | 1,01 s | 1,10 s |
| Memória ao abrir | 141 MB | 145 MB |
| Ferramentas | 29 | 45 |

Medianas de cinco aberturas no mesmo computador, com o disco já aquecido.

## Limites conhecidos

- **A IA real nunca foi usada nos testes**: a qualidade das respostas não foi medida. Confira sempre.
- Falta a conferência por uma pessoa: microfone, som, fotos e vídeos de celular, OneDrive e escalas de tela.
- Senha-mestra perdida não tem recuperação.
- A máscara antes do envio reconhece formatos conhecidos; nomes e endereços passam. Leia a prévia.
- O ffmpeg não acompanha o app, e os modelos de IA locais são baixados por botão.
- Ler um texto em voz alta e separar voz e instrumental **não fazem parte** desta versão.
- Só Windows 11.

## Para quem distribuir o executável

- Ele não é assinado: o SmartScreen ou o antivírus podem avisar.
- É preciso oferecer junto o código-fonte do Qt e do Qt for Python (LGPL-3.0) e do GEOS (LGPL-2.1).
- O modelo que tira o fundo das fotos (U²-Net) foi treinado com o conjunto DUTS, cuja licença não foi confirmada. Ele não
  vai no pacote, mas veja isso antes de uso comercial.
- Todas as licenças estão em [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

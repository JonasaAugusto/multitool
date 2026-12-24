# Backup no Google Drive: configuração

Regras conferidas na documentação oficial em 03/12/2026 (links no fim). O Google muda o console
com frequência; se um nome de menu diferir, procure por "Google Auth Platform".

## 1. Criar o projeto e ativar a API

1. Acesse <https://console.cloud.google.com/> e crie um projeto (ex.: `featherbox`).
2. Em **APIs e serviços → Biblioteca**, ative a **Google Drive API**.

## 2. Tela de consentimento (Google Auth Platform)

1. **Branding:** nome do app e e-mail de suporte. Não é preciso enviar logotipo (enviar logo/exibir
   marca exige verificação de marca).
2. **Público (Audience):** tipo **Externo**.
3. **Acesso a dados (Data Access):** adicione somente o escopo
   `https://www.googleapis.com/auth/drive.file`. Ele é classificado como **não sensível**.
4. **Público → Publicar app** (status **Em produção**).

> Importante: com usuário externo e status **Teste**, o Google emite um refresh token que **expira
> em 7 dias** (a exceção é só para escopos de nome, e-mail e perfil), ou seja, o backup pararia
> toda semana. Publique em produção.
>
> Verificação: o escopo `drive.file` não exige a verificação de escopo sensível/restrito. Pela
> documentação, apps de uso pessoal ou com menos de 100 usuários não precisam ser verificados; se
> aparecer o aviso "app não verificado", você pode prosseguir em "Avançado". Confira a situação na
> página **Central de verificação** do seu projeto.

## 3. Criar o cliente OAuth

1. **Clientes → Criar cliente → Tipo: App para computador (Desktop app)**.
2. Copie o **ID do cliente** e a **chave secreta**. O console só mostra a chave secreta completa
   **no momento da criação**; se perder, gere outra.
3. No Featherbox, abra **Configurações → Chaves e tokens → Cliente do Google**, clique em
   **Adicionar**, cole os dois e salve. Eles ficam cifrados neste computador.

Outra opção é um arquivo `.env` (nunca no git), na pasta de dados (`%LOCALAPPDATA%\Featherbox\.env`),
ao lado do `Featherbox.exe` ou na raiz do projeto. O botão **Importar do .env** leva os valores dele
para o app:

```
GOOGLE_CLIENT_ID=...apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=...
```

Em apps de computador a "chave secreta" não é realmente confidencial (o Google trata o app como
cliente público); por isso o fluxo usa **PKCE** e redirecionamento para `127.0.0.1`. Ainda assim,
não a publique.

Se houver valores em mais de um lugar, vale o guardado no app; depois, a variável de ambiente, o
`.env` da pasta de dados e, por último, o `.env` ao lado do programa.

## 4. Usar no app

1. Configurações → **Backup** → defina a **senha de recuperação** (mínimo 10 caracteres).
2. **Conectar conta Google**: o navegador abre; autorize o acesso.
3. **Fazer backup agora**. No seu Drive aparece a pasta **Featherbox Backup** com
   `featherbox-backup.zip`.

Depois disso o backup é automático: ao confirmar uma mudança de configuração/dado e ao **sair de
verdade** (ocultar na bandeja não conta). O mesmo arquivo é atualizado pelo ID, e o Drive guarda
revisões anteriores por um tempo.

## 5. Restaurar em um computador novo

1. Instale o Featherbox e informe, em **Chaves e tokens**, **o mesmo** ID e chave secreta (com outro
   cliente o escopo `drive.file` não enxerga o arquivo antigo).
2. Configurações → **Conectar conta Google** (mesma conta).
3. **Restaurar do Google Drive** → informe a senha de recuperação → confirme.
4. Informe novamente a chave da DeepSeek e as demais (elas não vão no backup).

Enquanto este computador não tiver enviado nem restaurado o backup que está no Drive, o envio
automático não o substitui (e avisa). **Fazer backup agora** substitui.

Sem o Drive: **Importar backup de arquivo** aceita um zip exportado pelo app ou baixado do Drive.

## Quando o acesso para de funcionar

- refresh token sem uso por **6 meses**, ou acesso revogado em <https://myaccount.google.com/permissions>;
- mais de **100 refresh tokens** ativos por conta e cliente (o mais antigo é invalidado);
- **clientes OAuth inativos por 6 meses são excluídos** pelo Google (há aviso por e-mail antes).

Nesses casos o app avisa; basta conectar de novo (ou recriar o cliente).

## O que vai (e o que não vai) no zip

| Vai (cifrado com a senha) | Não vai |
|---|---|
| preferências da tela de Configurações | chave de dados local (DPAPI) |
| dados das ferramentas (ex.: endereços do Ping) | todas as chaves de **Chaves e tokens** |
| parâmetros do scrypt e sal (em `manifest.json`) | tokens e client secret do Google |
| | sessão de login, IDs do Drive, arquivos da Lixeira |

**Sem a senha de recuperação não há como restaurar.**

## Referências oficiais

- <https://developers.google.com/identity/protocols/oauth2> (expiração de refresh token)
- <https://developers.google.com/identity/protocols/oauth2/native-app> (app de computador, PKCE)
- <https://developers.google.com/workspace/drive/api/guides/api-specific-auth> (escopo `drive.file`)
- <https://support.google.com/cloud/answer/15549945> (Teste x Produção)
- <https://support.google.com/cloud/answer/13464323> (quando a verificação não é exigida)
- <https://support.google.com/cloud/answer/15549257> (clientes OAuth e chave secreta)

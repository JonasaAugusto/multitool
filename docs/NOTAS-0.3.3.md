# Featherbox 0.3.3

Dois pedidos que facilitam o dia a dia: um botão de voltar nas ferramentas e uma senha
de entrada opcional no lugar do login de enfeite.

## Botão Voltar

Ao abrir uma ferramenta, aparece um botão **Voltar** no canto superior direito. Ele leva
à tela anterior (ou ao Início) e também funciona com **Alt + seta para a esquerda**. A
ferramenta continua aberta por baixo: voltar e entrar de novo não perde o que você digitou.

## Senha do app (opcional)

Saiu o login fixo `admin` / `1234`. Agora, na **primeira abertura**, você escolhe:

- **Criar uma senha** — o app mostra um **código de recuperação** (anote fora do app) e
  passa a pedir a senha ao abrir.
- **Usar sem senha** — o app abre direto, como antes de digitar qualquer coisa.

Dá para mudar quando quiser em **Configurações → Senha do app**: criar, trocar ou tirar.

### O que a senha é e o que não é

- Ela **fecha a janela** para quem usa o mesmo Windows que você.
- Ela **não cifra os seus dados** — isso já é feito pela chave protegida pela DPAPI do
  Windows. Por isso, **esquecer a senha não custa os seus dados**: o código de recuperação
  só serve para criar outra senha.
- Ela **não protege** de um vírus nem de quem tem controle do seu usuário do Windows.
- Fica **só neste computador** e **não entra no backup**.

Quem já usava o app escolhe uma vez, na primeira abertura desta versão.

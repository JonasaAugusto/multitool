# Resumidor de PDF ou link (`pdf_summary`)

Recebe um PDF ou o endereço de uma página pública e devolve um resumo estruturado (resumo,
pontos principais, prazos e datas, requisitos, pontos de atenção) feito pela DeepSeek.

- **IA:** DeepSeek Flash. O texto extraído só é enviado ao clicar em **Resumir** e sai do
  computador. O conteúdo é tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt).
- **Entrada:** arquivo `.pdf` ou link `http`/`https`; foco opcional.
- **Saída (`output_type`):** `texto`, `arquivo:md` (área temporária; use Salvar).
- **Limites:** 20 MB por arquivo ou download; 500 páginas; 200 mil caracteres de texto (o excesso
  é cortado, com aviso); 5 redirecionamentos; 60 s de download.
- **Não faz:** OCR de PDF digitalizado, PDF com senha, páginas que dependem de JavaScript ou login.
  Alguns sites recusam clientes automáticos (HTTP 403); nesse caso, salve a página em PDF.
- **Dependências:** `pypdf` (BSD-3-Clause), importado só ao ler um PDF.
- **Parâmetros pré-configuráveis:** `url`, `foco` (só preenchem a tela).

## Proteções no acesso a links (`featherbox_kit.net`)

- só `http` e `https`, sem usuário/senha no endereço;
- o nome é resolvido e **todos** os IPs precisam ser públicos (bloqueia loopback, redes privadas,
  link-local/metadados, CGNAT, multicast, reservados e formas IPv6 que embutem esses endereços);
- a conexão vai direto ao IP conferido, mantendo `Host` e SNI (sem janela para troca de DNS);
- cada redirecionamento é conferido de novo; cookies não são levados adiante;
- limite de tamanho também depois de descompactar;
- proxies do ambiente são ignorados (em redes que exigem proxy, baixe o arquivo e use o PDF).

## Reuso fora do app

`await logic.run(cliente, modelo, url="https://exemplo.com/artigo")` devolve o resumo em Markdown,
sem Qt.

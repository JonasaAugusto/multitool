# Material de terceiros

Nada abaixo é copiado para esta pasta: vem dentro dos pacotes de `requirements.txt`, sem mudança.

## Public Suffix List

- Diz onde termina o domínio de verdade: `com.br`, `gov.br`, `github.io`.
- Origem: <https://publicsuffix.org/list/public_suffix_list.dat>, na cópia de 2025-04-07 que vem no
  tldextract 5.4.0 (BSD-3-Clause)
- Licença: MPL-2.0

A ferramenta usa só essa cópia e nunca baixa outra. Terminações criadas depois são tratadas como
desconhecidas até o pacote ser atualizado.

## Tabelas de escritas e de caracteres parecidos do Unicode

- Dizem de que alfabeto é cada letra e quais têm o mesmo desenho.
- Origem: `Scripts.txt` e `confusables.txt`, do Unicode, convertidos para JSON pelo
  confusable-homoglyphs 3.3.1 (MIT)
- Licença: Unicode-3.0, <https://www.unicode.org/license.txt>

## Nomes de marcas e órgãos

Os nomes e domínios em `links.py` são só texto de comparação, para apontar endereços que os imitam.
Pertencem a seus donos, que não têm relação com esta ferramenta nem a aprovaram.

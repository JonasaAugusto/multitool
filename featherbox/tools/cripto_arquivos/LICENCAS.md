# Material de terceiros

## Vetores de teste do age

- Arquivo: `tests/vetores_age.json`
- Origem: <https://github.com/C2SP/CCTV>, pasta `age/testdata`, revisão
  `b88c4b206254ac543df240097e0f1fcc6a664821`
- Autoria: Copyright (c) 2022 The age Authors
- Licença: à escolha entre 0BSD, CC0 1.0 e Unlicense; aqui, 0BSD, que não exige aviso

Mudou só a embalagem: os vetores foram reunidos em um JSON, com cada arquivo em base64. Os grandes
continuam comprimidos com zlib (`compressed`).

Ficaram de fora os vetores `hybrid*`, `armor_hybrid` e `x25519*`, que testam chaves públicas, e o
campo `identity` dos demais, que traz chaves secretas de teste.

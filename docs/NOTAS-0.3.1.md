# Featherbox 0.3.1

Mais rápido: o app abre em menos tempo e trata várias imagens de uma vez.
Transcrição mais rápida para quem usa só o processador.
Novo: vídeo codificado na placa de vídeo, opcional e desligado por padrão.

## Desempenho

Medido num Ryzen 5 5500 com 16 GB de RAM e uma RTX 4060 Ti.

| O que | 0.3.0 | 0.3.1 |
|---|---|---|
| Abrir o app | 1,03 s | 0,93 s |
| Imagens em lote: 24 fotos para JPG menor | 3,1 s | 1,2 s |
| Imagens em lote: 24 fotos para WebP | 15,7 s | 3,5 s |
| Conversor: 24 fotos JPG para WebP | 19,9 s | 3,6 s |
| Transcrever 60 s de fala no processador | 29 s | 23 s |

- O resultado das imagens e o texto da transcrição são os mesmos da versão anterior.
- **Memória:** parado, o app usa o mesmo de antes. Durante um lote de imagens usa mais, com limite.

## Vídeo na placa de vídeo

O conversor, o corte exato e a gravação de legenda ganharam a opção **Codificar na placa de vídeo**.

- Só fica disponível se a placa passar num teste real. Se ela falhar no meio, o vídeo é refeito no processador.
- Foi de 1,6 a 4,4 vezes mais rápido nas medidas. O arquivo costuma sair maior, de 5% a cerca de 60%.
- Medido só em placa NVIDIA. Intel e AMD têm suporte, mas ainda sem medida.

## Correção

- Um arquivo `.env` ilegível não impede mais o app de abrir: ele é ignorado, com um aviso no registro.

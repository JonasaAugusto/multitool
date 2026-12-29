# Featherbox 0.3.2

Novo: aumentar imagem e tirar o fundo de lotes na placa de vídeo, muito mais rápido.
É um complemento opcional, da Microsoft, baixado só se você quiser.

## Placa de vídeo para imagens

Em **Aumentar resolução** e **Imagens em lote**, o cartão **Placa de vídeo (opcional)** baixa o complemento (24 MB).

Medido num Ryzen 5 5500 com uma RTX 4060 Ti, do arquivo ao arquivo:

| O que | Processador | Placa de vídeo |
|---|---|---|
| Aumentar 1000 x 750 em 4x, qualidade rápida | 10,9 s | 2,0 s |
| Aumentar 1000 x 750 em 4x, qualidade máxima | 3 min e 10 s | 9,5 s |
| Separar o fundo de 24 fotos, modelo Melhor | 9,7 s | 2,4 s |

- **O resultado é o mesmo:** a diferença medida foi de até 1 nível em 255, que não se vê.
- **Se a placa falhar**, o trabalho é refeito no processador, com aviso. O complemento só é instalado se ela passar num teste.
- **Imagem pequena ou poucas fotos não ganham nada:** nesse caso o lote usa o processador sozinho.
- Funciona em placas NVIDIA, AMD e Intel com DirectX 12, mas só foi medido em NVIDIA.

## Privacidade

- O complemento usa o DirectML, da Microsoft. Os termos dele dizem que pode coletar dados de uso e enviá-los à Microsoft,
  e não encontramos como desligar isso só nele. O aviso aparece antes de baixar.
- Suas imagens continuam sendo tratadas no seu computador. Sem o complemento, nada muda em relação à 0.3.1.

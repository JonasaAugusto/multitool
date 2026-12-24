# Licenças dos vocabulários

O código desta pasta é do Featherbox (MIT). Os dois vocabulários não acompanham o código: são
baixados só a pedido, em revisão fixa, e o SHA-256 é conferido ao baixar e ao carregar.

## DeepSeek V4 (MIT)

- Origem: <https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214>, arquivo `tokenizer.json`,
  revisão `1589ebaad349c28fa53ee02584ff0b48c1728522`, cerca de 6 MB.
- Publicado pelo próprio fabricante, sob a licença MIT.
- Serve ao `deepseek-flash` e ao `deepseek-v4-pro`: em 523 textos, deu os mesmos tokens que o
  vocabulário do V4 Pro 0813.

## o200k_base (MIT)

- Origem: <https://huggingface.co/Xenova/gpt-4o>, arquivo `tokenizer.json`, revisão
  `7956d98f2a83b2751a98ea7136fdf7fe6cf54e69`, cerca de 9 MB.
- **É uma conversão feita por terceiro**, não pela OpenAI. O original é o `o200k_base` do
  [tiktoken](https://github.com/openai/tiktoken), também MIT.
- Conferida contra o tiktoken 0.14.0 oficial em 523 textos (documentos e caracteres aleatórios):
  os tokens foram os mesmos.

As duas comparações foram feitas em 23/12/2026.

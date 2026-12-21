# Tabela de preços em PDF → Excel

Protótipo que lê a tabela de um fornecedor e gera uma planilha com produto, variação e preço, separando o que uma pessoa precisa conferir.

## Material do case

- [Case completo em um só PDF](apresentacao/Case_Completo_Caina_Pinel.pdf): discovery, desenho da solução e estimativa de ganho
- [Apresentação](apresentacao/Apresentacao_Case_Tabelas_de_Preco.pdf)
- [AS IS, TO BE e roteiro de discovery](apresentacao/AS_IS_TO_BE_e_Discovery.pdf)
- [Planilha gerada, leitura local](saida/Case_IA_Tabela_de_Precos_Exemplo_local.xlsx)
- [PDF de exemplo, fictício](entrada/Case_IA_Tabela_de_Precos_Exemplo.pdf)

## Duas formas de leitura

| | Local (padrão) | Com IA (`--ia`) |
|---|---|---|
| Como lê | Posição do texto na página e OCR do computador | Claude, com imagem e texto |
| Tokens e internet | Não usa | Usa, com cobrança |
| Dados | Não saem do computador | Vão para a API da Anthropic |
| Layout novo | Pode exigir ajuste em `extrator/local.py` | Tende a se adaptar melhor |

As duas passam pelas mesmas regras, pela mesma planilha e pela mesma conferência humana.

## Como funciona

1. **Leitura** (`leitura.py`): gera a imagem de cada página, separa texto oculto e detecta páginas escaneadas.
2. **Extração**: `local.py` com `ocr.py`, ou `extracao.py` com a IA. As duas preenchem o mesmo formulário (`modelos.py`).
3. **Regras** (`regras.py`): converte preços, aplica erratas, compara com o PDF e marca exceções.
4. **Pessoa**: decide na aba "Revisar". Nenhum preço suspeito é corrigido sozinho.

## Instalar (Python 3.10 ou mais novo)

```bash
python3.13 -m venv .venv
.venv/bin/pip install --only-binary=:all: -r requirements.txt
```

## Usar sem tokens

```bash
.venv/bin/python main.py entrada/Case_IA_Tabela_de_Precos_Exemplo.pdf
```

## Usar com IA (pago)

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/python main.py entrada/Case_IA_Tabela_de_Precos_Exemplo.pdf --ia
```

Nunca grave a chave no código. O modelo usado exige retenção de dados por 30 dias na Anthropic. A extração fica gravada em `saida/<nome>_ia.json`; para refazer a planilha sem pagar de novo, use `--extracao` com esse arquivo.

## Testar

```bash
.venv/bin/python -m pytest          # gratuito
.venv/bin/python -m pytest -m api   # extração real, pago
```

`testes/dados/extracao_referencia.json` é um gabarito transcrito à parte, não uma resposta da API. O programa não o usa.

## Limites conhecidos

- A versão local reconhece dois formatos: tabela com cabeçalho e lista de opções com preço. O que não reconhece vira pendência, não palpite.
- Na versão local, a leitura e a conferência usam o mesmo texto, então a conferência é menos independente que na versão com IA.
- O OCR do Mac leu bem a página escaneada do exemplo, mas não viu o traço "—": a célula vai para revisão. O OCR usado fora do Mac (RapidOCR) leu pior a mesma página e deixa mais itens para a pessoa completar.
- A conferência confirma que o preço existe na página, mas não que está na coluna certa. A comparação de proporções pega parte dessas trocas, por isso existe conferência por amostragem.
- Páginas escaneadas não têm texto para comparar: todas as suas linhas vão para revisão.
- A detecção de instruções maliciosas usa padrões conhecidos e pode falhar. A proteção principal é a IA não ter permissões e uma pessoa aprovar.
- Os limites de alerta (como o desvio de 25%) foram definidos com um único PDF. Precisam ser ajustados com tabelas reais.
- O PyMuPDF usa licença AGPL ou comercial: avaliar antes de usar em produção.

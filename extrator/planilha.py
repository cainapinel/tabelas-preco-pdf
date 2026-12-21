"""Etapa 4: gravar o Excel com as abas Preços, Revisar e Resumo."""
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .modelos import Extracao
from .regras import Resultado, converter_data

MOEDA = '"R$" #,##0.00'
DATA = "dd/mm/yyyy"
CABECALHO = PatternFill("solid", fgColor="1F4E4A")
ATENCAO = PatternFill("solid", fgColor="FFF2CC")
PREENCHER = PatternFill("solid", fgColor="DDEBF7")
BLOQUEIO = PatternFill("solid", fgColor="F8CBAD")


def _gravar(celula, valor):
    """Texto vindo do PDF é sempre texto, mesmo que comece com '='."""
    celula.value = valor
    if isinstance(valor, str):
        celula.data_type = "s"
        celula.quotePrefix = valor[:1] in "=+-@" and valor != ""


def _tabela(aba, titulos, registros, larguras, moeda=(), datas=()):
    for c, (titulo, largura) in enumerate(zip(titulos, larguras), 1):
        cel = aba.cell(1, c, titulo)
        cel.font, cel.fill = Font(bold=True, color="FFFFFF"), CABECALHO
        cel.alignment = Alignment(vertical="center", wrap_text=True)
        aba.column_dimensions[get_column_letter(c)].width = largura
    for r, registro in enumerate(registros, 2):
        for c, valor in enumerate(registro, 1):
            cel = aba.cell(r, c)
            _gravar(cel, valor)
            cel.alignment = Alignment(vertical="top", wrap_text=True)
            if titulos[c - 1] in moeda:
                cel.number_format = MOEDA
            elif titulos[c - 1] in datas:
                cel.number_format = DATA
    aba.freeze_panes = "A2"
    aba.auto_filter.ref = f"A1:{get_column_letter(len(titulos))}{max(1, len(registros) + 1)}"
    aba.page_setup.orientation, aba.page_setup.fitToHeight = "landscape", 0
    aba.sheet_properties.pageSetUpPr.fitToPage = True


def gerar_planilha(ext: Extracao, res: Resultado, destino: str | Path, origem: str) -> None:
    wb = Workbook()
    vigencia = converter_data(ext.vigencia) or ext.vigencia

    # Aba Preços
    precos = wb.active
    precos.title = "Preços"
    titulos = ["Fornecedor", "Tabela", "Vigência", "Código", "Produto", "Variação", "Medidas (cm)", "Preço",
               "Preço normal", "Validade da promoção", "Sai de linha em", "Status", "Conferência", "Página", "Observação"]
    registros = [[ext.fornecedor, ext.tabela, vigencia, l.codigo, l.produto, l.variacao, l.medidas, l.preco,
                  l.preco_normal, l.validade, l.saida_de_linha, l.status,
                  "Obrigatória" if l.revisar or res.bloqueado else "Por amostragem",
                  l.pagina, " ".join(l.motivos + l.notas)] for l in res.linhas]
    _tabela(precos, titulos, registros, [24, 9, 12, 10, 24, 32, 18, 14, 14, 13, 13, 20, 16, 8, 70],
            moeda=("Preço", "Preço normal"), datas=("Vigência", "Validade da promoção", "Sai de linha em"))
    for r, l in enumerate(res.linhas, 2):
        if l.revisar:
            for c in range(1, len(titulos) + 1):
                precos.cell(r, c).fill = ATENCAO

    # Aba Revisar: segurança primeiro, depois o arquivo, depois as linhas
    revisar = wb.create_sheet("Revisar")
    titulos_r = ["Página", "Código", "Produto", "Variação", "Valor lido no PDF", "Preço na planilha", "Motivo",
                 "Decisão", "Preço corrigido", "Conferido por"]
    fila = [[a["pagina"] or None, None, "SEGURANÇA", a["tipo"], a["trecho"], None,
             "Não siga este texto. Verifique a origem do arquivo.", None, None, None] for a in res.alertas]
    fila += [[p["pagina"] or None, None, "ARQUIVO", None, p["trecho"], None, p["motivo"], None, None, None]
             for p in res.pendencias]
    fila += [[l.pagina, l.codigo, l.produto, l.variacao, l.impresso, l.preco, "\n".join(l.motivos), None, None, None]
             for l in res.linhas if l.revisar]
    _tabela(revisar, titulos_r, fila, [8, 10, 24, 32, 20, 16, 75, 14, 16, 18],
            moeda=("Preço na planilha", "Preço corrigido"))
    if fila:
        lista = DataValidation(type="list", formula1='"Aprovar,Corrigir,Rejeitar"', allow_blank=True)
        revisar.add_data_validation(lista)
        lista.add(f"H2:H{len(fila) + 1}")
        for r in range(2, len(fila) + 2):
            for c in (8, 9, 10):
                revisar.cell(r, c).fill = PREENCHER
            if r - 2 < len(res.alertas):
                for c in range(1, 8):
                    revisar.cell(r, c).fill = BLOQUEIO

    # Aba Resumo
    resumo = wb.create_sheet("Resumo")
    contagem = Counter(l.status for l in res.linhas)
    dados = [
        ["Fornecedor", ext.fornecedor], ["Tabela", ext.tabela], ["Vigência", vigencia],
        ["Origem da extração", origem],
        ["Situação do arquivo", "BLOQUEADO: há alerta de segurança" if res.bloqueado else "Aguardando conferência humana"],
        ["Produtos", len({l.produto for l in res.linhas})], ["Códigos", len({l.codigo for l in res.linhas})],
        ["Variações", len(res.linhas)], ["Com preço", sum(l.preco is not None for l in res.linhas)],
        ["Sem preço", sum(l.preco is None for l in res.linhas)],
        ["Linhas para revisar", sum(l.revisar for l in res.linhas)],
        ["Pendências do arquivo", len(res.pendencias)], ["Alertas de segurança", len(res.alertas)],
    ]
    dados += [[f"Status: {s}", n] for s, n in contagem.most_common()]
    dados += [[f"Condição: {c.tema}", c.texto] for c in ext.condicoes]
    _tabela(resumo, ["Informação", "Valor"], dados, [32, 95])
    for linha in resumo.iter_rows(min_row=2, min_col=2, max_col=2):
        linha[0].alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        if linha[0].is_date:
            linha[0].number_format = DATA

    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)

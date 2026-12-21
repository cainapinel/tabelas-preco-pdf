"""Etapa 2, versão sem IA: lê a tabela pela posição do texto na página.

Reconhece dois formatos comuns: tabela com cabeçalho e lista de opções com preço.
O que não reconhece não é adivinhado: vira pendência na aba Revisar.
"""
import re
from typing import Optional

from .leitura import Documento, Segmento
from .modelos import Condicao, Errata, Extracao, ItemPreco
from .ocr import ler_imagem
from .regras import CODIGO, normalizar

PRECO = re.compile(r"(?:R\$\s*)?\d[\d.]*,\d{2}|R\$\s*\d[\d.]*")
SEM_PRECO = re.compile(r"[-–—]|sob consulta", re.IGNORECASE)
DATA = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
PARECE_PRECO = re.compile(r"[\d.,]{5,}")  # leitura imperfeita do OCR, como 4.250.00
PONTILHADO = re.compile(r"[.\s…]+")

COLUNAS = {
    "codigo": {"codigo", "cod", "referencia", "ref", "sku"},
    "produto": {"produto", "descricao", "modelo", "item"},
    "configuracao": {"configuracao", "versao", "variacao"},
    "medidas": {"medidas", "medidas cm", "dimensoes", "dimensoes cm", "medida"},
    "acabamento": {"acabamento", "tecido", "cor", "material"},
}
COLUNA_DE_PRECO_UNICO = {"preco", "valor", "preco r", "valor r"}


def _data(texto: str) -> Optional[str]:
    m = DATA.search(texto)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def _eh_preco(texto: str) -> bool:
    return bool(PRECO.fullmatch(texto) or SEM_PRECO.fullmatch(texto))


def _em_linhas(segmentos: list[Segmento]) -> list[list[Segmento]]:
    """Agrupa os textos que estão na mesma altura."""
    linhas: list[list[Segmento]] = []
    for s in sorted(segmentos, key=lambda s: s.meio):
        if linhas and s.meio - linhas[-1][-1].meio <= 0.4 * (s.y1 - s.y0):
            linhas[-1].append(s)
        else:
            linhas.append([s])
    return [sorted(l, key=lambda s: s.x0) for l in linhas]


# --- Formato 1: tabela com cabeçalho ---

def _papel(titulo: str) -> Optional[str]:
    n = normalizar(titulo)
    return next((papel for papel, nomes in COLUNAS.items() if n in nomes), None)


def _eh_cabecalho(linha: list[Segmento]) -> bool:
    return {"codigo", "produto"} <= {_papel(s.texto) for s in linha}


def _coluna(s: Segmento, cabecalho: list[Segmento]) -> int:
    """Coluna mais próxima, comparando borda esquerda, borda direita e centro."""
    def distancia(c):
        return min(abs(s.x0 - c.x0), abs(s.x1 - c.x1), abs(s.x0 + s.x1 - c.x0 - c.x1) / 2)
    return min(range(len(cabecalho)), key=lambda i: distancia(cabecalho[i]))


def _ler_tabelas(linhas, numero: int, ultimo_produto: str) -> tuple[list[ItemPreco], str]:
    itens, cabecalho, atual = [], None, {}
    for linha in linhas:
        if _eh_cabecalho(linha):
            cabecalho, atual = linha, {"produto": ultimo_produto}
            continue
        if cabecalho is None:
            continue
        campos, precos = {}, {}
        for s in linha:
            i = _coluna(s, cabecalho)
            papel = _papel(cabecalho[i].texto)
            if papel:
                campos[papel] = f"{campos.get(papel, '')} {s.texto}".strip()
            else:
                precos[i] = f"{precos.get(i, '')} {s.texto}".strip(" .")
        codigo = CODIGO.fullmatch(campos.get("codigo", ""))
        if not codigo and not any(_eh_preco(p) or PARECE_PRECO.fullmatch(p) for p in precos.values()):
            continue  # subtítulo, observação ou rodapé
        if codigo:  # linha nova: só o nome do produto pode ser herdado
            atual = {"produto": campos.get("produto") or ultimo_produto}
        atual = {**atual, **campos}
        ultimo_produto = atual["produto"]
        for i, c in enumerate(cabecalho):
            if _papel(c.texto):
                continue
            unico = normalizar(c.texto) in COLUNA_DE_PRECO_UNICO
            itens.append(ItemPreco(
                pagina=numero, codigo=atual.get("codigo"), produto=atual["produto"],
                configuracao=atual.get("configuracao"),
                acabamento=atual.get("acabamento") if unico else c.texto,
                medidas=atual.get("medidas"), preco_impresso=precos.get(i, ""),
                preco_riscado=None, promocao_ate=None))
    return itens, ultimo_produto


# --- Formato 2: nome do produto, código e lista de opções com preço ---

def _acima(alvo: Segmento, candidatos: list[Segmento], folga: float) -> Optional[Segmento]:
    """O candidato mais próximo acima, na mesma coluna da página."""
    validos = [c for c in candidatos if c.meio < alvo.meio and abs(c.x0 - alvo.x0) <= folga]
    return max(validos, key=lambda c: c.meio, default=None)


def _ler_listas(linhas, segmentos, numero: int) -> list[ItemPreco]:
    codigos = [s for s in segmentos if (m := CODIGO.match(s.texto)) and len(s.texto) < 60
               and re.match(r"\s*(?:[·|:–—-]|$)", s.texto[m.end():])]
    rodape = next((_data(s.texto) for s in segmentos if s.texto.startswith("*")), None)
    itens = []
    for linha in linhas:
        rotulo, riscado = None, None
        for s in linha:
            if PONTILHADO.fullmatch(s.texto):
                continue
            if not _eh_preco(s.texto):
                rotulo, riscado = s, None
                continue
            if s.riscado:
                riscado = s.texto
                continue
            codigo = rotulo and _acima(rotulo, codigos, folga=30)
            if not codigo:
                continue  # sem dono: a conferência com o PDF acusa a falta
            titulos = [t for t in segmentos if t.tamanho > codigo.tamanho * 1.15]
            titulo = _acima(codigo, titulos, folga=5)
            m = CODIGO.match(codigo.texto)
            detalhe = codigo.texto[m.end():].strip(" ·|:–—-") or None
            tem_medida = bool(detalhe and re.search(r"\d\s*[×x]\s*\d", detalhe))
            ordem = (round(codigo.x0 / 30), codigo.meio, s.meio)  # coluna da página, depois altura
            itens.append((ordem, ItemPreco(
                pagina=numero, codigo=m[0], produto=titulo.texto if titulo else "",
                configuracao=None if tem_medida else detalhe, acabamento=rotulo.texto.strip(" *."),
                medidas=detalhe if tem_medida else None, preco_impresso=s.texto, preco_riscado=riscado,
                promocao_ate=rodape if rotulo.texto.rstrip(" .").endswith("*") else None)))
    return [item for _, item in sorted(itens, key=lambda par: par[0])]


# --- Correções e dados gerais ---

def _ler_erratas(segmentos, numero: int, itens: list[ItemPreco]) -> list[Errata]:
    erratas = []
    for s in segmentos:
        codigo = CODIGO.search(s.texto)
        if not codigo or codigo.start() == 0 or len(s.texto.split()) < 7:
            continue
        frase, n = s.texto.lstrip("•*- "), normalizar(s.texto)
        precos, data = PRECO.findall(frase), _data(frase)
        if re.search(r"sai de linha|descontinuad|fora de linha", n):
            tipo = "sai_de_linha"
        elif data and len(precos) == 1 and re.search(r"depois de|a partir de|apos", n):
            tipo = "preco_apos_data"
        elif len(precos) == 1 and not data and re.search(r"errad|corret|corrig|correcao", n):
            tipo = "corrige_preco"
        else:
            tipo = "outro"  # não aplicada: vai para a aba Revisar
        nomes = {i.acabamento for i in itens if i.codigo == codigo[0] and i.acabamento
                 and re.search(rf"\b{re.escape(normalizar(i.acabamento))}\b", n)}
        erratas.append(Errata(pagina=numero, trecho=frase, tipo=tipo, codigo=codigo[0],
                              acabamento=nomes.pop() if len(nomes) == 1 else None,
                              preco=precos[0] if len(precos) == 1 else None, data=data))
    return erratas


def _ler_condicoes(linhas) -> list[Condicao]:
    return [Condicao(tema=l[0].texto.rstrip("."), texto=" ".join(s.texto for s in l[1:]))
            for l in linhas if len(l) > 1 and re.fullmatch(r"\d{1,2}\.", l[0].texto)]


def extrair_local(doc: Documento, motor_ocr: str | None = None) -> Extracao:
    itens, paginas, produto = [], [], ""
    for p in doc.paginas:
        segmentos = ler_imagem(p.imagem_png, motor_ocr) if p.escaneada else p.segmentos
        if p.escaneada:
            p.texto_ocr = "\n".join(s.texto for s in segmentos)
        linhas = _em_linhas(segmentos)
        paginas.append((p.numero, segmentos, linhas))
        if any(_eh_cabecalho(l) for l in linhas):
            novos, produto = _ler_tabelas(linhas, p.numero, produto)
        else:
            novos = _ler_listas(linhas, segmentos, p.numero)
        itens += novos

    capa = paginas[0][1] if paginas else []
    texto = "\n".join(s.texto for _, segs, _ in paginas for s in segs)
    tabela = re.search(r"tabela\s+(?:de\s+pre[çc]os\s+)?n[º°o.]*\s*(\d+)", texto, re.IGNORECASE)
    vigencia = re.search(r"vig[êe]ncia[^\n]{0,30}?(\d{2}/\d{2}/\d{4})", texto, re.IGNORECASE)
    return Extracao(
        fornecedor=max(capa, key=lambda s: s.tamanho).texto if capa else "",
        tabela=tabela[1] if tabela else None, vigencia=_data(vigencia[1]) if vigencia else None,
        condicoes=[c for _, _, linhas in paginas for c in _ler_condicoes(linhas)], itens=itens,
        erratas=[e for n, segs, _ in paginas for e in _ler_erratas(segs, n, itens)], textos_suspeitos=[])

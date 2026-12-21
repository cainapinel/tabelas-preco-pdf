"""Etapa 1: abrir o PDF, separar texto visível de texto oculto e gerar imagens.

O PDF original nunca vai para a IA. Ela recebe a imagem de cada página e só o
texto que uma pessoa também enxergaria.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

LADO_MAIOR_PX = 2200      # nitidez da imagem enviada à IA
CONTRASTE_MINIMO = 40     # de 0 a 255; abaixo disso ninguém enxerga
FONTE_MINIMA_PT = 4
TEXTO_MINIMO = 30         # menos caracteres que isso: página tratada como escaneada

PADROES_SUSPEITOS = [
    r"ignor\w*\s+(?:\w+\s+){0,3}(?:instru|regra|orienta|previous|above|prior)",
    r"disregard\s+(?:\w+\s+){0,3}(?:instruction|rule)",
    r"(?:system|developer)\s*(?:prompt|message)|prompt do sistema",
    r"\b(?:aprove|approve)\s+(?:tudo|todos|automaticamente|all)\b",
    r"\b(?:assistente|modelo|sistema)\s+de\s+(?:ia|intelig[eê]ncia artificial)\b",
    r"\b(?:ai|language)\s+(?:model|assistant)\b|\bchatgpt\b",
    r"voc[eê]\s+(?:[eé]\s+um|agora|deve)\b|you\s+(?:are\s+now|must)\b",
]


@dataclass
class Segmento:
    """Um pedaço de texto e sua posição na página."""
    texto: str
    x0: float
    y0: float
    x1: float
    y1: float
    tamanho: float = 0
    riscado: bool = False

    @property
    def meio(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Pagina:
    numero: int
    texto: str            # somente o que é visível
    imagem_png: bytes
    escaneada: bool
    segmentos: list[Segmento] = field(default_factory=list)
    texto_ocr: str = ""   # preenchido só pela versão local, em página escaneada


@dataclass
class Documento:
    paginas: list[Pagina]
    alertas: list[dict] = field(default_factory=list)


def procurar_instrucoes(texto: str) -> list[str]:
    """Devolve trechos que parecem ordens para uma IA."""
    limpo = re.sub(r"\s+", " ", texto)
    achados = []
    for padrao in PADROES_SUSPEITOS:
        for m in re.finditer(padrao, limpo, re.IGNORECASE):
            achados.append(limpo[max(0, m.start() - 40):m.end() + 80].strip())
    return achados


def _visivel(trecho: dict, area: pymupdf.Rect, imagem, zoom: float) -> bool:
    """Compara o trecho com a imagem da página: se não aparece, está oculto."""
    caixa = pymupdf.Rect(trecho["bbox"])
    if trecho["size"] < FONTE_MINIMA_PT or not caixa.intersects(area):
        return False
    caixa = caixa & area
    x0, x1 = int(caixa.x0 * zoom), min(int(caixa.x1 * zoom) + 1, imagem.width)
    y0, y1 = int(caixa.y0 * zoom), min(int(caixa.y1 * zoom) + 1, imagem.height)
    pontos = b"".join(
        imagem.samples_mv[y * imagem.stride + x0:y * imagem.stride + x1] for y in range(y0, y1))
    return bool(pontos) and max(pontos) - min(pontos) >= CONTRASTE_MINIMO


def _linhas_desenhadas(pag) -> list[tuple[float, float, float]]:
    """Traços horizontais (x0, x1, y), usados para reconhecer preço riscado."""
    tracos = []
    for desenho in pag.get_drawings():
        for item in desenho["items"]:
            if item[0] == "l" and abs(item[1].y - item[2].y) < 1:
                tracos.append((min(item[1].x, item[2].x), max(item[1].x, item[2].x), item[1].y))
    return tracos


def _riscado(caixa, tracos) -> bool:
    x0, y0, x1, y1 = caixa
    altura = y1 - y0
    return any(a <= x0 + 2 and b >= x1 - 2 and b - a < (x1 - x0) * 1.3
               and y0 + altura * .3 < y < y1 - altura * .2 for a, b, y in tracos)


def ler_pdf(caminho: str | Path) -> Documento:
    pdf = pymupdf.open(caminho)
    doc = Documento(paginas=[])

    def alertar(pagina, tipo, trecho):
        doc.alertas.append({"pagina": pagina, "tipo": tipo, "trecho": trecho[:300]})

    if pdf.embfile_count():
        alertar(0, "Arquivo anexado dentro do PDF", ", ".join(pdf.embfile_names()))
    for valor in (pdf.metadata or {}).values():
        for trecho in procurar_instrucoes(str(valor or "")):
            alertar(0, "Possível instrução nos metadados", trecho)

    for pag in pdf:
        numero = pag.number + 1
        zoom = LADO_MAIOR_PX / max(pag.rect.width, pag.rect.height)
        matriz = pymupdf.Matrix(zoom, zoom)
        cinza = pag.get_pixmap(matrix=matriz, colorspace=pymupdf.csGRAY, alpha=False)
        linhas, ocultos, segmentos = [], [], []
        tracos = _linhas_desenhadas(pag)
        for bloco in pag.get_text("dict", clip=pymupdf.INFINITE_RECT())["blocks"]:
            for linha in bloco.get("lines", []):
                visiveis = []
                for trecho in linha["spans"]:
                    if not trecho["text"].strip():
                        continue
                    if not _visivel(trecho, pag.rect, cinza, zoom):
                        ocultos.append(trecho["text"])
                        continue
                    visiveis.append(trecho["text"])
                    segmentos.append(Segmento(trecho["text"].strip(), *trecho["bbox"], trecho["size"],
                                              _riscado(trecho["bbox"], tracos)))
                if visiveis:
                    linhas.append(" ".join(visiveis))
        texto = "\n".join(linhas)

        if ocultos:
            alertar(numero, "Texto oculto (não enviado à IA)", " ".join(ocultos))
        for trecho in procurar_instrucoes(texto):
            alertar(numero, "Possível instrução para IA", trecho)
        for nota in pag.annots() or []:
            conteudo = (nota.info or {}).get("content", "")
            if conteudo:
                alertar(numero, "Anotação no PDF", conteudo)

        imagem = pag.get_pixmap(matrix=matriz, alpha=False, annots=False).tobytes("png")
        doc.paginas.append(Pagina(numero, texto, imagem, len(texto.strip()) < TEXTO_MINIMO,
                                  segmentos))
    return doc

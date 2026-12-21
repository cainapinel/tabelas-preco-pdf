"""OCR local para páginas escaneadas. Roda no computador, sem internet e sem tokens.

No Mac usa o Vision, que já vem no sistema. Nos demais, usa o RapidOCR.
"""
from collections import Counter

from .leitura import Segmento

TAMANHO_DA_FAIXA = 6  # pixels, para medir o alinhamento das linhas


def _vision(png: bytes) -> list[tuple]:
    import pymupdf
    import Vision
    from Foundation import NSData

    imagem = pymupdf.Pixmap(png)
    pedido = Vision.VNRecognizeTextRequest.alloc().init()
    pedido.setRecognitionLanguages_(["pt-BR"])
    pedido.setUsesLanguageCorrection_(False)  # não "corrigir" códigos e preços
    leitor = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(png, len(png)), None)
    ok, erro = leitor.performRequests_error_([pedido], None)
    if not ok:
        raise RuntimeError(f"Falha no OCR: {erro}")
    itens = []
    for r in pedido.results() or []:
        pontos = [(p.x * imagem.width, (1 - p.y) * imagem.height)
                  for p in (r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft())]
        itens.append((str(r.topCandidates_(1)[0].string()), pontos))
    return itens


def _rapidocr(png: bytes) -> list[tuple]:
    from rapidocr_onnxruntime import RapidOCR

    resultado, _ = RapidOCR()(png)
    return [(texto, pontos) for pontos, texto, _ in resultado or []]


def _inclinacao(centros: list[tuple[float, float]]) -> float:
    """Procura o ângulo em que mais textos ficam alinhados na mesma linha."""
    def alinhamento(k):
        faixas = Counter(round((y - k * x) / TAMANHO_DA_FAIXA) for x, y in centros)
        return sum(n * n for n in faixas.values())
    candidatos = sorted((i / 1000 for i in range(-40, 41)), key=abs)
    return max(candidatos, key=alinhamento)


def ler_imagem(png: bytes, motor: str | None = None) -> list[Segmento]:
    if motor is None:
        try:
            import Vision  # noqa: F401
            motor = "vision"
        except ImportError:
            motor = "rapidocr"
    itens = _vision(png) if motor == "vision" else _rapidocr(png)
    caixas = []
    for texto, pontos in itens:
        xs, ys = [p[0] for p in pontos], [p[1] for p in pontos]
        caixas.append((texto.strip(), min(xs), sum(ys) / 4, max(xs), max(ys) - min(ys)))
    k = _inclinacao([((x0 + x1) / 2, y) for _, x0, y, x1, _ in caixas])
    segmentos = []
    for texto, x0, y, x1, altura in caixas:
        reto = y - k * (x0 + x1) / 2
        segmentos.append(Segmento(texto, x0, reto - altura / 2, x1, reto + altura / 2, altura))
    return segmentos

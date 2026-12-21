"""Etapa 3: regras de negócio em Python puro. Aqui não há IA.

Nenhum preço é corrigido por suposição: na dúvida, a linha vai para revisão.
"""
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Optional

from .leitura import Documento
from .modelos import Extracao

DESVIO_MAXIMO = 0.25  # distância aceita do padrão das outras linhas da tabela
CODIGO = re.compile(r"\b[A-Z]{2,5}-?\d{2,5}\b")
PRECO_NO_TEXTO = re.compile(r"R\$\s*(\d[\d.]*(?:,\d{2})?)|(?<![\d.,])(\d{1,3}(?:\.\d{3})*,\d{2})(?!\d)")


@dataclass
class Linha:
    codigo: str
    produto: str
    variacao: str
    acabamento: str
    medidas: str
    pagina: int
    impresso: str
    preco: Optional[Decimal]
    status: str = "Com preço"
    preco_normal: Optional[Decimal] = None
    validade: Optional[date] = None
    saida_de_linha: Optional[date] = None
    motivos: list[str] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)

    @property
    def revisar(self) -> bool:
        return bool(self.motivos)


@dataclass
class Resultado:
    linhas: list[Linha]
    pendencias: list[dict]   # problemas do arquivo, sem uma linha específica
    alertas: list[dict]      # segurança

    @property
    def bloqueado(self) -> bool:
        return bool(self.alertas)


def normalizar(texto: Optional[str]) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).split())


def converter_preco(texto: Optional[str]) -> Optional[Decimal]:
    """'R$ 2.350' e '2.350,00' viram 2350. Formato desconhecido vira None."""
    t = re.sub(r"R\$|\s", "", texto or "")
    if not re.fullmatch(r"(\d{1,3}(\.\d{3})+|\d+)(,\d{2})?", t):
        return None
    return Decimal(t.replace(".", "").replace(",", "."))


def converter_data(texto: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(texto) if texto else None
    except ValueError:
        return None


def reais(valor: Decimal) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _criar_linhas(ext: Extracao) -> list[Linha]:
    linhas = []
    for i in ext.itens:
        acabamento = (i.acabamento or "").strip(" *")
        variacao = " · ".join(p for p in (i.configuracao, acabamento) if p) or "Única"
        linha = Linha(i.codigo or "", i.produto, variacao, acabamento,
                      re.sub(r"(?<=\d)\s*x\s*(?=\d)", " × ", re.sub(r"\s*cm$", "", i.medidas or "")),
                      i.pagina, i.preco_impresso, converter_preco(i.preco_impresso))
        if linha.preco is None:
            impresso = i.preco_impresso.strip()
            if normalizar(impresso) == "sob consulta":
                linha.status = "Sob consulta"
            elif re.fullmatch(r"[-–—]+", impresso):
                linha.status = "Não oferecido"
                linha.notas.append("Traço na tabela, interpretado como opção não oferecida.")
            else:
                linha.status = "Ilegível"
                linha.motivos.append(f"Preço não reconhecido: '{impresso}'." if impresso else
                                     "Célula vazia ou não lida: conferir no PDF.")
        elif linha.preco <= 0:
            linha.motivos.append("Preço zero.")
        elif "," not in i.preco_impresso:
            linha.notas.append(f"Impresso sem centavos: {i.preco_impresso}.")
        if not i.codigo or not i.produto.strip():
            linha.motivos.append("Item sem código ou sem nome de produto.")
        if i.preco_riscado or i.promocao_ate:
            linha.status = "Promoção"
            linha.preco_normal = converter_preco(i.preco_riscado)
            linha.validade = converter_data(i.promocao_ate)
            ate = f" até {linha.validade:%d/%m/%Y}" if linha.validade else ""
            linha.motivos.append(f"Preço promocional{ate}: confirmar valor e prazo.")
            if not linha.validade or linha.preco_normal is None:
                linha.motivos.append("Promoção sem prazo ou sem preço normal legível.")
        linhas.append(linha)
    return linhas


def _achar_alvo(errata, linhas: list[Linha]) -> list[Linha]:
    """Todas as palavras do acabamento da errata devem estar na variação."""
    palavras = set(normalizar(errata.acabamento).split())
    return [l for l in linhas if errata.codigo and l.codigo == errata.codigo
            and palavras <= set(normalizar(l.variacao).split())]


def _aplicar_erratas(ext: Extracao, linhas: list[Linha], pendencias: list[dict]) -> None:
    for e in ext.erratas:
        alvos, preco, data = _achar_alvo(e, linhas), converter_preco(e.preco), converter_data(e.data)
        completa = {"corrige_preco": preco, "preco_apos_data": preco and data,
                    "sai_de_linha": data}.get(e.tipo)
        # Mudar preço exige um alvo único; saída de linha pode valer para vários.
        ambigua = not alvos or (e.tipo != "sai_de_linha" and len(alvos) != 1)
        if not completa or ambigua:
            pendencias.append({"pagina": e.pagina, "motivo": "Errata não aplicada: item ou dados não identificados.",
                               "trecho": e.trecho})
            continue
        for l in alvos:
            l.motivos.append(f"Errata (pág. {e.pagina}): “{e.trecho}”")
            if e.tipo == "corrige_preco":
                l.preco, l.status = preco, "Corrigido por errata"
            elif e.tipo == "sai_de_linha":
                l.saida_de_linha = data
            elif l.preco_normal is not None and (l.preco_normal != preco or l.validade != data):
                l.motivos.append("A errata não bate com a promoção impressa.")
            else:
                l.preco_normal, l.validade = preco, data


def _conferir_com_o_pdf(ext: Extracao, linhas: list[Linha], doc: Documento, pendencias: list[dict]) -> None:
    """Compara, nos dois sentidos, os preços da IA com os do texto da página."""
    paginas = {p.numero: p for p in doc.paginas}
    lidos = defaultdict(Counter)
    for i in ext.itens:
        lidos[i.pagina].update(v for v in map(converter_preco, (i.preco_impresso, i.preco_riscado)) if v is not None)
    for e in ext.erratas:
        if (v := converter_preco(e.preco)) is not None:
            lidos[e.pagina][v] += 1

    codigos_lidos = {i.codigo for i in ext.itens}
    impressos = {}
    for n, p in paginas.items():
        impressos[n] = Counter(converter_preco(a or b) for a, b in PRECO_NO_TEXTO.findall(p.texto or p.texto_ocr))
        for codigo in sorted(set(CODIGO.findall(p.texto or p.texto_ocr)) - codigos_lidos):
            pendencias.append({"pagina": n, "motivo": f"O código {codigo} está no PDF, mas falta na extração.",
                               "trecho": ""})
        if p.escaneada:
            if not lidos[n]:
                pendencias.append({"pagina": n, "motivo": "Página escaneada sem nenhum preço extraído.", "trecho": ""})
        for valor, qtd in (impressos[n] - lidos[n]).items():
            pendencias.append({"pagina": n, "motivo": f"{reais(valor)} está no PDF, mas falta na extração ({qtd}x).",
                               "trecho": ""})

    for l, item in zip(linhas, ext.itens):
        p = paginas.get(l.pagina)
        if p is None:
            l.motivos.append("A página informada pela IA não existe.")
        elif p.escaneada:
            l.motivos.append("Página escaneada: comparar com a imagem.")
        else:
            for v in map(converter_preco, (item.preco_impresso, item.preco_riscado)):
                if v is not None and lidos[l.pagina][v] > impressos[l.pagina][v]:
                    l.motivos.append(f"{reais(v)} não foi encontrado (ou aparece menos vezes) no texto da página.")
    for e in ext.erratas:
        v, p = converter_preco(e.preco), paginas.get(e.pagina)
        if v is not None and (p is None or (not p.escaneada and v not in impressos[e.pagina])):
            pendencias.append({"pagina": e.pagina, "motivo": f"Preço de errata ({reais(v)}) não existe no PDF.",
                               "trecho": e.trecho})


def _achar_precos_suspeitos(linhas: list[Linha]) -> None:
    grupos = defaultdict(list)
    for l in linhas:
        if l.preco:
            grupos[(l.codigo, l.variacao.removesuffix(l.acabamento), l.medidas)].append(l)

    # Regra 1: em faixas numeradas (Grade 1, Grade 2...), o preço não deve cair.
    for grupo in grupos.values():
        faixas = []
        for l in grupo:
            if m := re.fullmatch(r"(\D+?)\s*(\d+)", normalizar(l.acabamento)):
                faixas.append((m[1], int(m[2]), l))
        faixas.sort(key=lambda f: f[:2])
        for (nome_a, _, a), (nome_b, _, b) in zip(faixas, faixas[1:]):
            if nome_a == nome_b and b.preco < a.preco:
                b.motivos.append(f"{b.acabamento} ({reais(b.preco)}) custa menos que {a.acabamento} ({reais(a.preco)}).")

    # Regra 2: a proporção entre acabamentos deve ser parecida em toda a tabela.
    proporcoes = defaultdict(list)
    for grupo in grupos.values():
        if len(grupo) >= 4:
            meio = median(l.preco for l in grupo)
            for l in grupo:
                proporcoes[normalizar(l.acabamento)].append((l.preco / meio, meio, l))
    for coluna in proporcoes.values():
        if len(coluna) < 5:
            continue
        padrao = median(p for p, _, _ in coluna)
        for p, meio, l in coluna:
            if abs(p / padrao - 1) > DESVIO_MAXIMO:
                l.motivos.append(f"Fora do padrão da tabela: o esperado seria perto de {reais(padrao * meio)}. "
                                 "Confirmar com o fornecedor.")


def processar(ext: Extracao, doc: Documento) -> Resultado:
    pendencias: list[dict] = []
    linhas = _criar_linhas(ext)
    _conferir_com_o_pdf(ext, linhas, doc, pendencias)
    _aplicar_erratas(ext, linhas, pendencias)
    _achar_precos_suspeitos(linhas)
    repetidas = Counter((l.codigo, normalizar(l.variacao), l.medidas) for l in linhas)
    for l in linhas:
        if repetidas[(l.codigo, normalizar(l.variacao), l.medidas)] > 1:
            l.motivos.append("Item repetido na extração.")
    if not linhas:
        pendencias.append({"pagina": 0, "motivo": "Nenhum preço extraído.", "trecho": ""})
    alertas = doc.alertas + [
        {"pagina": t.pagina, "tipo": "Instrução apontada pela IA", "trecho": t.trecho} for t in ext.textos_suspeitos]
    return Resultado(linhas, pendencias, alertas)

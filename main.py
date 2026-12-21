"""Lê uma tabela de preços em PDF e gera a planilha para conferência.

Sem tokens (padrão): python main.py entrada/tabela.pdf
Com IA (pago):       python main.py entrada/tabela.pdf --ia
Refazer a planilha:  python main.py entrada/tabela.pdf --extracao saida/tabela_ia.json
"""
import argparse
import sys
from pathlib import Path

from extrator.leitura import ler_pdf
from extrator.local import extrair_local
from extrator.modelos import Extracao
from extrator.planilha import gerar_planilha
from extrator.regras import processar


def main() -> int:
    ap = argparse.ArgumentParser(description="Tabela de preços em PDF para Excel")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--saida", type=Path, help="padrão: saida/<nome>_local.xlsx ou _ia.xlsx")
    ap.add_argument("--ia", action="store_true", help="lê com a API do Claude (pago)")
    ap.add_argument("--extracao", type=Path, help="JSON já extraído; não lê o PDF de novo")
    args = ap.parse_args()
    if not args.pdf.is_file():
        print(f"Arquivo não encontrado: {args.pdf}", file=sys.stderr)
        return 1
    destino = args.saida or Path("saida") / f"{args.pdf.stem}{'_ia' if args.ia else '_local'}.xlsx"

    doc = ler_pdf(args.pdf)
    if args.extracao:
        ext = Extracao.model_validate_json(args.extracao.read_text(encoding="utf-8"))
        origem = f"Extração gravada em {args.extracao.name}"
    elif args.ia:
        from extrator.extracao import ErroExtracao, extrair_com_ia  # só carrega a API se for usada

        print("Lendo as páginas com IA. Pode levar alguns minutos.")
        try:
            ext, modelo = extrair_com_ia(doc)
        except ErroExtracao as e:
            print(f"Erro: {e}", file=sys.stderr)
            return 1
        origem = f"IA: {modelo}"
        json_saida = destino.with_suffix(".json")  # permite reprocessar sem pagar de novo
        json_saida.parent.mkdir(parents=True, exist_ok=True)
        json_saida.write_text(ext.model_dump_json(indent=2), encoding="utf-8")
    else:
        ext = extrair_local(doc)
        origem = "Leitura local por regras e OCR, sem IA e sem tokens"

    res = processar(ext, doc)
    gerar_planilha(ext, res, destino, origem)
    print(f"Planilha: {destino}")
    print(f"{len(res.linhas)} variações, {sum(l.revisar for l in res.linhas)} para revisar, "
          f"{len(res.pendencias)} pendências do arquivo, {len(res.alertas)} alertas de segurança.")
    if res.bloqueado:
        print("ATENÇÃO: arquivo bloqueado para aprovação automática. Veja a aba Revisar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

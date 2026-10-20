# -*- coding: utf-8 -*-
"""Execucao headless do pipeline completo (JSON + CSV + relatorio).

Reproduz o que a interface faz, porem por linha de comando (util para lotes
grandes, execucao em lote/agendada e para MEDIR a extracao depois de uma
alteracao no algoritmo).

O que faz, nesta ordem:
    1. faz BACKUP dos artefatos atuais (notas_fiscais.json/.csv e
       relatorio_normalizacao.txt) em `_backup_antes_<carimbo>/`;
    2. roda `NF_reader.processar_pasta` (mesmo pipeline da interface) sobre a
       pasta informada, reconstruindo o JSON do zero sem reaproveitar valores
       de uma execucao anterior do extrator;
    3. mostra o resumo final (notas, parciais, falhas, anomalias, duracao).

Uso:
    python reprocessar_notas.py                 # pasta do projeto (MAP)
    python reprocessar_notas.py "..\\.."        # 03_NOTAS_FISCAIS (lote todo)
    python reprocessar_notas.py "..\\.." --sem-backup
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

DIRETORIO_BASE = Path(__file__).resolve().parent
if str(DIRETORIO_BASE) not in sys.path:
    sys.path.insert(0, str(DIRETORIO_BASE))

from core.leitura_documento import MAX_SIDE_LEN_PADRAO, TEXT_SCORE_PADRAO

NOME_JSON = "notas_fiscais.json"
NOME_CSV = "notas_fiscais.csv"
NOME_RELATORIO = "relatorio_normalizacao.txt"
NOME_XML_JSON = "notas_fiscais_xml.json"
NOME_TEXTO_OCR = "ocr_textos.json"


def _progresso(percentual, mensagem):
    print("[%3d%%] %s" % (percentual, mensagem), flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Roda o pipeline de extracao (JSON + CSV + relatorio).")
    parser.add_argument("pasta", nargs="?", default=str(DIRETORIO_BASE),
                        help="Pasta raiz com os PDFs (padrao: a do script).")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-side-len", type=int,
                        default=int(MAX_SIDE_LEN_PADRAO),
                        help="Maior lado da imagem no OCR (px). O padrao "
                             "interno do RapidOCR (2000) reduz a pagina.")
    parser.add_argument("--text-score", type=float,
                        default=float(TEXT_SCORE_PADRAO),
                        help="Confianca minima do texto reconhecido.")
    parser.add_argument("--sem-ocr", action="store_true")
    parser.add_argument("--sem-xml", action="store_true",
                        help="Nao processar arquivos XML da NF-e.")
    parser.add_argument("--sem-backup", action="store_true",
                        help="Nao faz backup dos artefatos existentes.")
    args = parser.parse_args(argv)

    from NF_reader import processar_pasta  # import tardio (evita custo ao testar)

    pasta = Path(args.pasta).resolve()
    if not pasta.is_dir():
        print("Pasta inexistente:", pasta)
        return 2

    if not args.sem_backup:
        carimbo = time.strftime("%Y%m%d_%H%M%S")
        backup = pasta / f"_backup_antes_{carimbo}"
        backup.mkdir(exist_ok=True)
        for nome in (NOME_JSON, NOME_CSV, NOME_RELATORIO, NOME_XML_JSON,
                     NOME_TEXTO_OCR):
            origem = pasta / nome
            if origem.exists():
                shutil.copy2(origem, backup / nome)
                print("backup:", nome, "->", backup.name)
        antigo = pasta / NOME_JSON
        if antigo.exists():
            # move (nao apaga) para o pipeline reconstruir do zero
            shutil.move(str(antigo), str(backup / ("ORIGINAL_" + NOME_JSON)))

    inicio = time.time()
    resultado = processar_pasta(pasta, usar_ocr=not args.sem_ocr, dpi=args.dpi,
                                apenas_adicionar=False,
                                processar_xml=not args.sem_xml,
                                ocr_max_side_len=args.max_side_len,
                                ocr_text_score=args.text_score,
                                callback_progresso=_progresso)
    print("Duracao: %.1f s" % (time.time() - inicio))
    print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

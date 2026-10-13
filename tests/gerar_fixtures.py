# -*- coding: utf-8 -*-
"""Gera ``tests/fixtures_ocr.json`` a partir de um JSON de notas.

Uso:
    python tests/gerar_fixtures.py [JSON_ORIGEM]

O JSON de origem precisa conter, por nota, o campo ``texto_ocr`` (texto do OCR
com as coordenadas ``[pN y=.. x=..] TEXTO``). As fixtures sao congeladas para
que os testes de segmentacao sejam deterministicos e nao dependam de reexecutar
o OCR.
"""

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ORIGEM_PADRAO = RAIZ / "_notas_fiscales_BACKUP.json"
DESTINO = Path(__file__).resolve().parent / "fixtures_ocr.json"


def main(argv=None):
    argv = list(argv or sys.argv[1:])
    origem = Path(argv[0]) if argv else ORIGEM_PADRAO
    if not origem.is_absolute():
        origem = RAIZ / origem
    if not origem.exists():
        print(f"!! JSON de origem inexistente: {origem}")
        return 1
    dados = json.loads(origem.read_text(encoding="utf-8"))
    saida = {}
    for _chave, nota in dados.items():
        arquivo = nota.get("arquivo")
        texto = nota.get("texto_ocr")
        if not arquivo or not texto:
            continue
        saida[arquivo] = {
            "texto_ocr": texto,
            "chave_de_acesso": nota.get("chave_de_acesso"),
            "numero_nota": nota.get("numero_nota"),
        }
    DESTINO.write_text(json.dumps(saida, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    print(f"fixtures geradas para {len(saida)} notas -> {DESTINO}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

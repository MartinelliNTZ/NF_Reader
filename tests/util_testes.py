# -*- coding: utf-8 -*-
"""Utilitarios dos testes do extrator de notas fiscais.

* ``itens_de_texto_ocr`` reconstroi a lista de itens do OCR a partir do campo
  ``texto_ocr`` gravado no JSON (formato ``[p1 y=108 x=2205] TEXTO``).
* ``item`` monta um item sintetico para os casos que nao existem nos PDFs.
* ``Fixtures`` carrega ``tests/fixtures_ocr.json`` (texto do OCR dos PDFs
  reais deste lote), permitindo testar a segmentacao de produtos sem reexecutar
  o OCR - que e lento e nao deterministico entre versoes do motor.

IMPORTANTE (honestidade dos testes): os testes que usam estas fixtures validam
o algoritmo sobre o TEXTO DO OCR JA ARMAZENADO. A validacao sobre o PDF
original (nova leitura) e feita separadamente por ``core/extrair_notas.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

CAMINHO_FIXTURES = Path(__file__).resolve().parent / "fixtures_ocr.json"

_RX_LINHA = re.compile(r"^\[p(\d+)\s+y=(-?[\d.]+)\s+x=(-?[\d.]+)\]\s?(.*)$")


def itens_de_texto_ocr(texto: str) -> list:
    """Converte o campo ``texto_ocr`` gravado no JSON em itens do OCR."""
    itens = []
    for linha in str(texto or "").splitlines():
        m = _RX_LINHA.match(linha.strip())
        if not m:
            continue
        itens.append({
            "texto": m.group(4),
            "pagina": int(m.group(1)),
            "y": float(m.group(2)),
            "x": float(m.group(3)),
            "conf": 1.0,
        })
    return itens


def item(texto, x, y, pagina=1, conf=1.0, altura=None):
    """Item sintetico; com ``altura`` tambem preenche o bounding box."""
    it = {"texto": texto, "x": float(x), "y": float(y), "pagina": pagina,
          "conf": conf}
    if altura:
        it["y0"] = float(y) - altura / 2.0
        it["y1"] = float(y) + altura / 2.0
        it["x0"] = float(x) - 10.0
        it["x1"] = float(x) + 10.0
    return it


def carregar_fixtures() -> dict:
    """Le ``tests/fixtures_ocr.json`` -> {arquivo: {"texto_ocr": ...}}."""
    return json.loads(CAMINHO_FIXTURES.read_text(encoding="utf-8"))


def itens_da_nota(arquivo: str, fixtures=None) -> list:
    dados = fixtures if fixtures is not None else carregar_fixtures()
    registro = dados.get(arquivo)
    if registro is None:
        raise KeyError(f"fixture ausente para {arquivo}")
    return itens_de_texto_ocr(registro["texto_ocr"])


def produtos_da_nota(arquivo: str, fixtures=None) -> list:
    """Extrai os produtos da nota usando a fixture de OCR."""
    from core.tabela_produtos import extrair_produtos_do_documento
    return extrair_produtos_do_documento(itens_da_nota(arquivo, fixtures))


def processar_itens(itens, arquivo, dpi=300.0) -> dict:
    """Executa as Etapas C-F sobre itens ja lidos (sem reexecutar o OCR).

    Reproduz exatamente o que ``processar_pdf`` faz DEPOIS da leitura: extrai os
    campos, normaliza os numeros BR, valida as consistencias (Etapa F) e monta
    a auditoria/status. Permite testar a extracao de forma deterministica.
    """
    from core.extrair_notas import (avaliar_completude, extrair_infos,
                                    montar_auditoria)
    from core.normalizar_numeros import normalizar_campos_numericos
    from core.validar_fiscal import validar_consistencia

    info = extrair_infos(itens, arquivo, dpi=dpi)
    normalizar_campos_numericos(info)
    consistencia = validar_consistencia(info)
    info["alertas"] = list(dict.fromkeys(
        list(info.get("alertas") or []) + consistencia["alertas"]))
    info["peso_estimado_kg"] = consistencia["peso_estimado_kg"]
    info["alertas_por_item"] = consistencia["por_produto"]
    status, motivo = avaliar_completude(info, info.get("chave_valida"))
    info["status_extracao"] = status
    if motivo:
        info["motivo_extracao_parcial"] = motivo
    info["revisao_manual"] = bool(info.get("alertas")) or any(
        (p or {}).get("revisao_manual") for p in (info.get("produtos") or []))
    montar_auditoria(info)
    return info


def nota_da_fixture(arquivo: str, fixtures=None) -> dict:
    """Extrai a nota inteira (campos + produtos + auditoria) da fixture."""
    return processar_itens(itens_da_nota(arquivo, fixtures), arquivo)

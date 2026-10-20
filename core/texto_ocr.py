# -*- coding: utf-8 -*-
"""Exportacao do TEXTO do OCR para um JSON externo (um registro por arquivo).

Motivacao
---------
O texto lido de cada PDF era guardado apenas dentro do JSON acumulador
(``texto_ocr``), misturado aos dados fiscais. Isso deixava o arquivo grande e
dificultava auditar a leitura. Este modulo mantem um arquivo SEPARADO
(``ocr_textos.json``) com, para cada arquivo processado:

* origem da leitura (``ocr`` ou ``texto`` nativo do PDF);
* parametros usados (DPI, ``max_side_len``, ``text_score``);
* o texto na ordem de leitura (mesmo formato do campo ``texto_ocr``);
* os itens estruturados (pagina, bbox, centro, confianca e posicao relativa);
* um resumo de qualidade (confianca media/minima e itens de baixa confianca).

O arquivo e ACUMULATIVO: reprocessar uma pasta atualiza somente os registros
dos arquivos reprocessados e preserva os demais.

Estrutura do arquivo
--------------------
::

    {
      "gerado_em": "2026-10-20T10:00:00",
      "atualizado_em": "2026-10-20T10:00:00",
      "pasta_raiz": "...",
      "configuracao": {"dpi": 300, "max_side_len": 4000, "text_score": 0.5},
      "total_arquivos": 2,
      "arquivos": {
        "8643.pdf": {
          "arquivo": "8643.pdf",
          "caminho_relativo": "8643.pdf",
          "origem_texto": "ocr",
          "dpi": 300,
          "paginas": 1,
          "quantidade_itens": 320,
          "confianca_media": 0.94,
          "confianca_minima": 0.52,
          "itens_baixa_confianca": 4,
          "texto": "[p1 y=108 x=2205] NF-e\n...",
          "texto_por_pagina": [{"pagina": 1, "texto": "..."}],
          "itens": [{"texto": "...", "pagina": 1, "x": 0.0, ...}],
          "diagnostico": {...},
          "hash_arquivo": "...",
          "gerado_em": "..."
        }
      }
    }
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

NOME_ARQUIVO_TEXTO_OCR = "ocr_textos.json"

# Itens com confianca abaixo deste valor sao contados no resumo (nao sao
# descartados: continuam no JSON para auditoria e para o extrato fiscal).
LIMIAR_CONFIANCA_BAIXA = 0.80


# ---------------------------------------------------------------------------
# Texto e qualidade
# ---------------------------------------------------------------------------

def texto_linear(itens) -> str:
    """Texto na ordem de leitura, no formato historico ``[p1 y=.. x=..]``.

    O mesmo formato e usado pelo campo ``texto_ocr`` e pelos utilitarios de
    teste (``tests/util_testes.py``), que reconstroem os itens a partir dele.
    """
    ordenados = sorted(
        itens or [],
        key=lambda e: (e.get("pagina") or 0, e.get("y") or 0.0,
                       e.get("x") or 0.0),
    )
    linhas = []
    for e in ordenados:
        pagina = e.get("pagina")
        y = e.get("y")
        x = e.get("x")
        y_txt = f"{float(y):.0f}" if isinstance(y, (int, float)) else "-"
        x_txt = f"{float(x):.0f}" if isinstance(x, (int, float)) else "-"
        linhas.append(f"[p{pagina} y={y_txt} x={x_txt}] {e.get('texto', '')}")
    return "\n".join(linhas)


def resumo_confianca(itens) -> dict:
    """Confianca media/minima e contagem de itens de baixa confianca."""
    valores = [
        float(e["conf"]) for e in (itens or [])
        if isinstance(e.get("conf"), (int, float))
    ]
    if not valores:
        return {"confianca_media": None, "confianca_minima": None,
                "itens_baixa_confianca": 0}
    return {
        "confianca_media": round(sum(valores) / len(valores), 4),
        "confianca_minima": round(min(valores), 4),
        "itens_baixa_confianca": sum(
            1 for v in valores if v < LIMIAR_CONFIANCA_BAIXA),
    }


def _itens_por_pagina(itens) -> list:
    """Agrupa o texto linear por pagina (facilita revisar paginas do DANFE)."""
    por_pagina: dict[int, list] = {}
    for e in itens or []:
        pagina = int(e.get("pagina") or 0)
        por_pagina.setdefault(pagina, []).append(e)
    return [
        {"pagina": pagina, "texto": texto_linear(por_pagina[pagina])}
        for pagina in sorted(por_pagina)
    ]


# ---------------------------------------------------------------------------
# Registro por arquivo
# ---------------------------------------------------------------------------

def montar_registro(
    arquivo_rel,
    itens,
    origem="ocr",
    dpi=None,
    diagnostico=None,
    hash_arquivo=None,
    paginas=None,
) -> dict:
    """Monta o registro de texto de UM arquivo (PDF) processado."""
    itens = list(itens or [])
    numeros_pagina = {
        int(e.get("pagina")) for e in itens if e.get("pagina") is not None
    }
    rel = str(arquivo_rel or "").replace("\\", "/")

    registro = {
        "arquivo": rel,
        "caminho_relativo": rel,
        "origem_texto": origem,
        "dpi": dpi,
        "paginas": (max(numeros_pagina) if numeros_pagina
                    else (paginas if paginas is not None else 0)),
        "quantidade_itens": len(itens),
        "texto": texto_linear(itens),
        "texto_por_pagina": _itens_por_pagina(itens),
        "itens": [_item_serializavel(e) for e in itens],
        "diagnostico": diagnostico or {},
        "hash_arquivo": hash_arquivo,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
    }
    registro.update(resumo_confianca(itens))
    return registro


# ---------------------------------------------------------------------------
# Persistencia (acumulativa)
# ---------------------------------------------------------------------------

def carregar_textos(caminho) -> dict:
    """Carrega ``ocr_textos.json`` -> estrutura normalizada (nunca falha).

    Aceita tambem arquivos antigos/parciais: se o JSON nao tiver a chave
    ``arquivos``, o proprio conteudo e tratado como o mapa de arquivos.
    """
    caminho = Path(caminho)
    vazio = {
        "gerado_em": None,
        "atualizado_em": None,
        "pasta_raiz": None,
        "configuracao": {},
        "total_arquivos": 0,
        "arquivos": {},
    }
    if not caminho.exists():
        return vazio

    try:
        with caminho.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except Exception:  # noqa: BLE001 - arquivo corrompido: recomeca
        return vazio

    if not isinstance(dados, dict):
        return vazio

    if isinstance(dados.get("arquivos"), dict):
        base = dict(vazio)
        base.update({k: v for k, v in dados.items() if k != "arquivos"})
        base["arquivos"] = {
            str(k): v for k, v in dados["arquivos"].items()
            if isinstance(v, dict)
        }
    else:
        # formato antigo: {arquivo: registro}
        base = dict(vazio)
        base["arquivos"] = {
            str(k): v for k, v in dados.items() if isinstance(v, dict)
        }

    base["total_arquivos"] = len(base["arquivos"])
    return base


def registrar_arquivo(textos, arquivo_rel, registro) -> dict:
    """Insere/atualiza o registro do arquivo no acervo (in-place)."""
    if not isinstance(textos, dict):
        textos = {}
    arquivos = textos.setdefault("arquivos", {})
    arquivos[str(arquivo_rel).replace("\\", "/")] = registro
    textos["total_arquivos"] = len(arquivos)
    textos["atualizado_em"] = datetime.now().isoformat(timespec="seconds")
    return textos


def salvar_textos(textos, caminho) -> Path:
    """Grava ``ocr_textos.json`` de forma atomica (tmp + replace)."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)

    textos = dict(textos or {})
    agora = datetime.now().isoformat(timespec="seconds")
    textos.setdefault("gerado_em", agora)
    textos["atualizado_em"] = agora
    textos["total_arquivos"] = len(textos.get("arquivos") or {})

    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as arquivo:
        json.dump(textos, arquivo, ensure_ascii=False, indent=2)
    os.replace(tmp, caminho)
    return caminho


def obter_texto(textos, arquivo_rel) -> str | None:
    """Texto de um arquivo dentro do acervo (aceita wrapper ou mapa direto)."""
    if not isinstance(textos, dict):
        return None
    arquivos = textos.get("arquivos")
    if not isinstance(arquivos, dict):
        arquivos = textos
    registro = arquivos.get(str(arquivo_rel or "").replace("\\", "/"))
    if not isinstance(registro, dict):
        return None
    texto = registro.get("texto")
    return texto if texto else None

def _item_serializavel(item) -> dict:
    """Copia somente campos serializaveis/homogeneos do item do OCR."""
    campos = ("texto", "pagina", "x", "y", "x0", "x1", "y0", "y1",
              "largura", "altura", "conf", "x_rel", "y_rel")
    saida = {}
    for campo in campos:
        valor = item.get(campo)
        if isinstance(valor, (str, int, float, bool)) or valor is None:
            saida[campo] = valor
    return saida

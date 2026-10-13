# -*- coding: utf-8 -*-
"""Etapa A (leitura) e Etapa B (interpretacao espacial) do pipeline.

Responsabilidades
-----------------
* Ler o PDF com **texto nativo** (PyMuPDF) ou, quando o texto nativo nao serve,
  com **OCR** (RapidOCR); OpenCV entra no tratamento da imagem quando preciso.
* Preservar, para cada token reconhecido: texto original, pagina, **bounding
  box completo**, coordenadas do centro, confianca do OCR e a secao/regiao.
* **Normalizar as posicoes** em relacao ao tamanho da pagina (``*_rel``), para
  permitir comparacao entre documentos com resolucoes diferentes.
* Avaliar a **qualidade do texto nativo** antes de decidir se o OCR pode ser
  dispensado, e permitir uma **nova leitura direcionada** de regioes criticas
  (ex.: a faixa da chave de acesso) quando a confianca for baixa.
"""

from __future__ import annotations

try:
    import pymupdf  # versao nova (1.24+)
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # versao antiga

DPI_REFERENCIA = 300.0


# ---------------------------------------------------------------------------
# Itens e normalizacao de posicao
# ---------------------------------------------------------------------------

def _item_de_box(box, texto, conf, pagina, escala, largura, altura):
    """Monta um item do OCR com bbox, centro, confianca e posicao relativa."""
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    x0, x1 = min(xs) * escala, max(xs) * escala
    y0, y1 = min(ys) * escala, max(ys) * escala
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    return {
        "texto": texto, "pagina": pagina, "x": cx, "y": cy,
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "altura": max(0.0, y1 - y0), "largura": max(0.0, x1 - x0),
        "conf": float(conf),
        "x_rel": cx / largura if largura else None,
        "y_rel": cy / altura if altura else None,
    }


# ---------------------------------------------------------------------------
# Texto nativo
# ---------------------------------------------------------------------------

def ler_paginas_texto(caminho, dpi=DPI_REFERENCIA):
    """Le o texto embutido no PDF preservando o bounding box de cada palavra."""
    itens = []
    escala = float(dpi or DPI_REFERENCIA) / 72.0
    doc = pymupdf.open(caminho)
    try:
        for p in doc:
            largura = p.rect.width * escala
            altura = p.rect.height * escala
            for (x0, y0, x1, y1, pal, *_resto) in p.get_text("words"):
                itens.append(_item_de_box(
                    [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], pal, 1.0,
                    p.number + 1, escala, largura, altura))
    finally:
        doc.close()
    return itens if itens else None


def qualidade_texto_nativo(itens) -> dict:
    """Avalia se o texto nativo e suficiente (dispensa o OCR).

    Criterios: volume de caracteres alfanumericos e presenca de rotulos que
    SEMPRE existem num DANFE. Texto nativo vazio/parcial -> OCR.
    """
    if not itens:
        return {"suficiente": False, "itens": 0, "caracteres": 0, "rotulos": 0}
    caracteres = sum(len(str(e.get("texto") or "")) for e in itens)
    compacto_total = "".join(
        "".join(c for c in str(e.get("texto") or "").lower()
                if c.isalnum()) for e in itens)
    rotulos = sum(1 for r in ("dadosdoproduto", "chavedeacesso", "cnpj",
                              "destinatario", "naturezadaoperacao")
                  if r in compacto_total)
    suficiente = caracteres >= 400 and rotulos >= 2 and len(itens) >= 30
    return {"suficiente": bool(suficiente), "itens": len(itens),
            "caracteres": caracteres, "rotulos": rotulos}


# ---------------------------------------------------------------------------
# OCR (RapidOCR) + OpenCV para o tratamento da imagem
# ---------------------------------------------------------------------------

_OCR_ENGINE = None


def obter_engine_ocr():
    """Instancia (uma vez) o motor RapidOCR."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        print(">> Inicializando motor de OCR (RapidOCR)...")
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _pixmap_para_bgr(pix):
    """Pixmap do PyMuPDF -> imagem BGR (numpy) para o RapidOCR."""
    import cv2
    import numpy as np
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    if pix.n == 4:
        return cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
    if pix.n == 3:
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def _itens_da_imagem(img_bgr, engine, pagina, escala, largura, altura,
                     desloc=(0.0, 0.0)):
    """Roda o OCR numa imagem e devolve os itens ja convertidos de escala."""
    resultado, _elapse = engine(img_bgr)
    itens = []
    if not resultado:  # quando nao detecta nada, o resultado e None
        return itens
    for box, texto, conf in resultado:
        it = _item_de_box(box, texto, conf, pagina, escala, largura, altura)
        if desloc != (0.0, 0.0):
            for campo in ("x", "x0", "x1"):
                it[campo] += desloc[0]
            for campo in ("y", "y0", "y1"):
                it[campo] += desloc[1]
            it["x_rel"] = it["x"] / largura if largura else None
            it["y_rel"] = it["y"] / altura if altura else None
        itens.append(it)
    return itens


def ler_paginas_ocr(caminho, engine, dpi=DPI_REFERENCIA):
    """OCR de todas as paginas, com bbox e coordenadas normalizadas.

    As caixas devolvidas pelo RapidOCR ja estao em PIXELS da imagem renderizada
    (``dpi``), portanto NAO recebem a conversao de pontos do PDF (``dpi/72``)
    usada no texto nativo - as duas leituras ficam no mesmo sistema de
    coordenadas (pixels na resolucao pedida).
    """
    itens = []
    escala = float(dpi or DPI_REFERENCIA) / 72.0
    doc = pymupdf.open(caminho)
    try:
        for p in doc:
            largura = p.rect.width * escala
            altura = p.rect.height * escala
            img = _pixmap_para_bgr(p.get_pixmap(dpi=dpi))
            itens.extend(_itens_da_imagem(img, engine, p.number + 1, 1.0,
                                          largura, altura))
    finally:
        doc.close()
    return itens


def reler_regiao(caminho, pagina, y0, y1, engine, dpi=DPI_REFERENCIA,
                 margem=40.0, zoom=2.5):
    """NOVA LEITURA da regiao critica (ex.: faixa da chave de acesso).

    Renderiza apenas a faixa indicada, ampliada ``zoom`` vezes, e refaz o OCR.
    As coordenadas devolvidas voltam ao sistema de coordenadas da pagina
    completa, para que os novos itens possam COMPLEMENTAR/SUBSTITUIR os antigos
    (ex.: recuperar digitos que a leitura global perdeu). A decisao de aceitar
    ou nao o resultado continua sendo do validador fiscal - nunca se altera um
    digito apenas para o DV passar.
    """
    escala = float(dpi or DPI_REFERENCIA) / 72.0
    fator_pt = 1.0 / escala  # pixel (a 'dpi') -> ponto do PDF
    doc = pymupdf.open(caminho)
    try:
        if not (1 <= int(pagina) <= doc.page_count):
            return []
        p = doc[int(pagina) - 1]
        largura = p.rect.width * escala
        altura = p.rect.height * escala
        y0pt = max(0.0, (float(y0) - margem) * fator_pt)
        y1pt = min(p.rect.height, (float(y1) + margem) * fator_pt)
        if y1pt <= y0pt:
            return []
        clip = pymupdf.Rect(0, y0pt, p.rect.width, y1pt)
        pix = p.get_pixmap(dpi=int(round(float(dpi) * zoom)), clip=clip)
        img = _pixmap_para_bgr(pix)
        # a imagem do recorte esta em pixels a dpi*zoom: /zoom devolve as
        # coordenadas ao sistema da pagina (pixels a 'dpi'), como os demais itens
        return _itens_da_imagem(img, engine, int(pagina), 1.0 / zoom,
                                largura, altura,
                                desloc=(0.0, y0pt * escala))
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Escolha da fonte de texto (Etapa A)
# ---------------------------------------------------------------------------

def ler_documento(caminho, engine=None, dpi=DPI_REFERENCIA, sem_ocr=False):
    """Devolve ``(itens, origem, diagnostico)``.

    * tenta o texto nativo e AVALIA sua qualidade;
    * se o nativo nao bastar e o OCR estiver disponivel, roda o OCR e fica com
      a leitura de melhor qualidade (nunca pior);
    * ``sem_ocr`` desliga completamente o OCR.
    """
    diag = {"origem": None, "nativo": None, "ocr": None}
    nativo = None
    try:
        nativo = ler_paginas_texto(caminho, dpi=dpi)
    except Exception as erro:  # noqa: BLE001
        diag["erro_nativo"] = str(erro)
    q_nativo = qualidade_texto_nativo(nativo)
    diag["nativo"] = q_nativo

    if sem_ocr or engine is None:
        if nativo:
            diag["origem"] = "texto"
            return nativo, "texto", diag
        return None, None, diag
    if q_nativo["suficiente"]:
        diag["origem"] = "texto"
        return nativo, "texto", diag

    por_ocr = None
    try:
        por_ocr = ler_paginas_ocr(caminho, engine, dpi)
    except Exception as erro:  # noqa: BLE001
        diag["erro_ocr"] = str(erro)
    q_ocr = qualidade_texto_nativo(por_ocr)
    diag["ocr"] = q_ocr
    if por_ocr and (not nativo or q_ocr["caracteres"] > q_nativo["caracteres"]):
        diag["origem"] = "ocr"
        return por_ocr, "ocr", diag
    if nativo:
        diag["origem"] = "texto"
        return nativo, "texto", diag
    diag["origem"] = "ocr" if por_ocr else None
    return por_ocr, diag["origem"], diag
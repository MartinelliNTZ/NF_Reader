# -*- coding: utf-8 -*-
"""Extracao de Notas Fiscais (NF-e / DANFE) de PDFs em pasta e subpastas.

Pipeline (etapas independentes e testaveis)
------------------------------------------
    A. leitura        -> core/leitura_documento.py  (texto nativo x OCR,
                         bounding box, confianca, posicoes normalizadas)
    B. espaco         -> core/leitura_documento.py  (bbox/posicao por token)
    C. secoes         -> core/tabela_produtos.py    (ancoras de cada bloco)
    D. tabelas        -> core/tabela_produtos.py    (linhas, colunas, itens)
    E. candidatos     -> core/tabela_produtos.py + este modulo (escolhe o valor
                         de cada campo por evidencia, guardando a procedencia)
    F. validacao      -> core/validar_fiscal.py     (chave, numero, pesos,
                         quantidades, duplicidade) + core/classificador_produtos.py

Prioridades (nesta ordem): descricao completa do produto, nome normalizado,
chave de acesso, numero da NF, peso bruto, peso liquido, quantidade e
classificacao do produto. Campos secundarios (data, serie, emitente,
destinatario, NCM, CFOP, precos) sao preservados.

Regras de ouro
--------------
* NUNCA criar produto que nao exista no documento;
* NUNCA perder produto identificavel;
* NUNCA inventar chave/valor: o digito verificador nao e "reparado" apenas para
  passar - so se recalcula quando os 43 digitos aparecem integralmente e a
  estrutura (UF, modelo, CNPJ, serie, numero) confere com o documento;
* preservar ``descricao_original`` (texto do OCR) e ``nome_produto_normalizado``
  em campos SEPARADOS.

Compatibilidade: a linha de comando (``--raiz``, ``--json``, ``--dpi``,
``--sem-ocr``, ``--so-novas``, ``--log``) e a estrutura do JSON acumulador sao
mantidas; o registro ganhou campos de auditoria/deduplicacao.

Uso:
    python core/extrair_notas.py [--raiz PASTA] [--json ARQ.json] [--dpi 300]
                                 [--sem-ocr] [--so-novas] [--log ARQ.log]

Requisitos: pip install pymupdf opencv-python rapidocr-onnxruntime
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import sys
import traceback
import unicodedata
from pathlib import Path

try:  # executado como pacote: core.extrair_notas
    from .classificador_produtos import classificar
    from .leitura_documento import (DPI_REFERENCIA, MAX_SIDE_LEN_PADRAO,
                                    TEXT_SCORE_PADRAO, ler_documento,
                                    ler_paginas_texto, obter_engine_ocr,
                                    reler_regiao)
    from .normalizar_numeros import (generar_reporte,
                                     normalizar_campos_numericos,
                                     normalizar_numero)
    from .rastreio import configurar_log, log
    from .tabela_produtos import (UNIDADES_VOLUME, detectar_secoes,
                                  extrair_produtos_do_documento)
    from .validar_fiscal import (UF_POR_CODIGO, decompor_chave, escolher_chave,
                                 montar_contexto, validar_consistencia)
except ImportError:  # execucao direta: python core/extrair_notas.py
    from classificador_produtos import classificar
    from leitura_documento import (DPI_REFERENCIA, MAX_SIDE_LEN_PADRAO,
                                   TEXT_SCORE_PADRAO, ler_documento,
                                   ler_paginas_texto, obter_engine_ocr,
                                   reler_regiao)
    from normalizar_numeros import (generar_reporte,
                                    normalizar_campos_numericos,
                                    normalizar_numero)
    from rastreio import configurar_log, log
    from tabela_produtos import (UNIDADES_VOLUME, detectar_secoes,
                                 extrair_produtos_do_documento)
    from validar_fiscal import (UF_POR_CODIGO, decompor_chave, escolher_chave,
                                montar_contexto, validar_consistencia)

# ---------------------------------------------------------------------------
# Utilidades de normalizacao de texto
# ---------------------------------------------------------------------------

def _sem_acentos(texto):
    s = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in s if not unicodedata.combining(c))


def normaliza(texto):
    """Minusculas sem acento, mantendo pontuacao."""
    return _sem_acentos(str(texto)).lower()


def compacta(texto):
    """Somente letras/digitos, tudo junto - usado p/ casar rotulos."""
    return "".join(c for c in normaliza(texto) if c.isalnum())


REG_DATA = r"\d{2}[./]\d{2}[./]\d{4}"
REG_CNPJ = r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"
REG_CPF = r"\d{3}\.\d{3}\.\d{3}-\d{2}"
# valor monetario: estrutura estrita (milhar com '.', decimal com ',')...
REG_VALOR = r"\d{1,3}(?:\.\d{3})*,\d{2}(?!\d)"
# ...e variante tolerante (OCR troca a virgula decimal por ponto e/ou corta
# decimais: "215.380,4", "11.284.80"). O lookahead final evita capturar apenas
# um PEDACO do numero (era assim que "215.380,4" virava "215.38").
REG_VALOR_TOL = r"\d{1,3}(?:[.,]\d{3})*[.,]\d{1,4}(?!\d)"
# peso (bruto/liquido) no bloco VOLUMES TRANSPORTADOS do DANFE
REG_PESO = r"([0-9][0-9.,]{0,14})"



# ---------------------------------------------------------------------------
# Etapa E - localizacao de rotulos e escolha do valor (por evidencia)
# ---------------------------------------------------------------------------
# A comparacao de rotulos e feita sobre o texto COMPACTADO (minusculas, sem
# acento e sem pontuacao) e por SUBSTRING, cobrindo as deformacoes do OCR.

ROTULOS_PESO_LIQUIDO = (
    "peso liquido", "peso l\u00edquido", "p\u00easo l\u00edquido",
    "peso liquid0", "pes0 liquido", "pes0 liquid0",      # OCR: O -> 0
    "peso l1quido", "peso l1quid0",                       # OCR: I/l -> 1
    "peso liouido", "peso liou1do",                       # OCR: Q -> O
    "peso liquldo", "peso llquido", "peso liqdo", "peso liqud0",
    "peso liquido kg", "peso l\u00edquido (kg)", "peso liquido kgs",
    "peso liquidokg",
    "peso liq",                                           # rotulo cortado
)

ROTULOS_PESO_BRUTO = (
    "peso bruto", "peso bruto kg", "peso brut0", "pes0 bruto", "peso brutto",
    "peso bru",
)

# Rotulos que NUNCA sao "valores" (excluidos ao buscar o valor ao lado).
ROTULOS_EXCLUIR = {
    "nomerazaosocial", "razaosocial", "social", "destinatarioremetente",
    "cnpjcpf", "cnpicpf", "cnpi", "cnpj", "cpfcnpj", "datadeemissao",
    "datadeentradasaida", "datadeentradasaid", "dataderecebimento", "endereco",
    "municipio", "bairro", "cep", "uf", "pais", "fonefax", "fone",
    "inscricaoestadual", "inscricao", "estadual", "hora",
    "inscestadualsubtributaria", "serie", "valordanota",
    "naturezadaoperacao", "naturaleza", "protdeautorizacao", "protocolo",
    "chavedeacesso", "formadepagamento", "formapagamento", "valortroco",
    "calculoimposto", "valordofrete", "valordoseguro", "desconto",
    "valortotaldosprodutos", "valordoicms", "basedecalculodoicms",
    "valordoicmsdesubstituicao", "basedecalculodoicmsdesubstituicao",
    "valortotaldanota", "vlraproxdostributos", "codigoannt",
    "placadoveiculo", "placadovehiculo", "pesobruto", "pesoliquido",
    "numeracao", "marca", "especie", "quantidade", "dadosdoprodutoservicos",
    "dadosdoprodutoservicios", "dadosadicionais", "datosadicionais",
    "informacoescomplementarias", "reservadoaofisco",
    "identificadaeassinatura", "osprodutosconstantesn",
    "transportadorvolumestransportados", "transportador", "datadeemisao",
    "crtcodigoregime", "crtcodigo", "3regimennormal", "normal", "folha",
    "consultaautenticidadenoportalnacionaldanfe",
    "wwwnfefazendagovbrportal", "ounositedasafautorizadora",
    "documentoauxiliarda", "notafiscaleletronica", "fretes",
}


def _juntar_linhas(cands, dy_max=16, gap_max=180):
    """Agrupa tokens da mesma linha em ordem de x (para match de rotulos)."""
    linhas = []
    for e in sorted(cands, key=lambda t: (t["pagina"], t["y"], t["x"])):
        if linhas:
            ult = linhas[-1][-1]
            if (e["pagina"] == ult["pagina"]
                    and abs(e["y"] - ult["y"]) <= dy_max
                    and e["x"] - ult["x"] <= gap_max):
                linhas[-1].append(e)
                continue
        linhas.append([e])
    return linhas


def achar_rotulo_multitoken(cands, alvos):
    """Match de rotulo unindo tokens adjacentes da mesma linha."""
    for linha in _juntar_linhas(cands):
        partes = [compacta(e["texto"]) for e in linha]
        concat = "".join(partes)
        for alvo in alvos:
            if not alvo or alvo not in concat:
                continue
            pos = concat.find(alvo)
            acc = 0
            for tok, part in zip(linha, partes):
                if acc <= pos < acc + len(part) or (pos < acc <= pos + len(alvo)):
                    return tok
                acc += len(part)
    # fuzzy (typos do emissor/OCR, ex.: 'ADICIOINAIS')
    for linha in _juntar_linhas(cands):
        partes = [compacta(e["texto"]) for e in linha]
        concat = "".join(partes)
        for alvo in alvos:
            if len(alvo) < 6:
                continue
            n = len(alvo)
            for w in (n - 1, n, n + 1):
                if w < 6 or w > len(concat):
                    continue
                for i in range(len(concat) - w + 1):
                    if concat[i] != alvo[0]:
                        continue
                    if difflib.SequenceMatcher(
                            None, concat[i:i + w], alvo).ratio() < 0.9:
                        continue
                    acc = 0
                    for tok, part in zip(linha, partes):
                        if acc <= i < acc + len(part) or (i < acc <= i + n):
                            return tok
                        acc += len(part)
    return None


def achar_rotulo(itens, rotulos, y_min=0, y_max=1e18, pagina=None):
    """Localiza o token de um rotulo (por substring do texto compactado)."""
    alvos = [compacta(r) for r in rotulos]
    cands = [e for e in itens
             if y_min <= e["y"] <= y_max
             and (pagina is None or e["pagina"] == pagina)]
    for e in cands:
        ct = compacta(e["texto"])
        for alvo in alvos:
            if alvo and alvo in ct:
                return e
    return achar_rotulo_multitoken(cands, alvos)


def _token_valor(itens, rotulo, padrao, margem=45, abre_lado=False,
                 y_min=None, y_max=None, pagina=None, lado="direita"):
    """Procura o TOKEN do valor na mesma linha (ao lado) ou na linha de baixo."""
    x0, y0 = rotulo["x"], rotulo["y"]
    cand = []
    for e in itens:
        if pagina is not None and e["pagina"] != pagina:
            continue
        if y_min is not None and e["y"] < y_min:
            continue
        if y_max is not None and e["y"] > y_max:
            continue
        dx = e["x"] - x0
        dy = abs(e["y"] - y0)
        dy_assinado = e["y"] - y0
        if (-5 <= dy_assinado <= margem + 25) and abs(dx) <= 70:
            # Valores empilhados ficam abaixo do rotulo. A tolerancia negativa
            # pequena cobre variacoes da caixa, mas evita capturar o campo de
            # identificacao da linha imediatamente acima.
            penalidade_acima = 8000 if dy_assinado < 0 else 0
            cand.append((abs(dy_assinado) + penalidade_acima,
                         abs(dx), e))
        elif dy <= margem:
            if lado == "ambos":
                ok = -300 <= dx <= 900
            elif lado == "esquerda":
                ok = -300 <= dx <= -5
            else:
                ok = (0 if abre_lado else 10) <= dx <= 900
            if ok:
                cand.append((dy, dx, e))
    cand.sort(key=lambda t: (t[0] + 0.35 * t[1], t[1]))
    for _dy, _dx, e in cand:
        if e is rotulo:
            continue
        ct = compacta(e["texto"])
        if any(ct.startswith(r) for r in ROTULOS_EXCLUIR):
            continue
        if re.search(padrao, e["texto"]):
            return e
    return None


def valor_ao_lado(itens, rotulo, padrao, margem=45, abre_lado=False,
                  y_min=None, y_max=None, pagina=None, lado="direita"):
    """Procura o valor na mesma linha (ao lado) ou na linha de abaixo."""
    e = _token_valor(itens, rotulo, padrao, margem, abre_lado=abre_lado,
                     y_min=y_min, y_max=y_max, pagina=pagina, lado=lado)
    if not e:
        return None
    m = re.search(padrao, e["texto"])
    if m.lastindex:
        return m.group(1).strip()
    return m.group(0).strip()


def _linha_de(e, itens, dy=8, gap_max=220):
    """Texto dos tokens da MESMA linha de 'e' no segmento continuo (por x)."""
    msm = [t for t in itens
           if t["pagina"] == e["pagina"] and abs(t["y"] - e["y"]) <= dy]
    msm.sort(key=lambda t: t["x"])
    segmentos, atual = [], []
    for t in msm:
        if atual and t["x"] - atual[-1]["x"] > gap_max:
            segmentos.append(atual)
            atual = []
        atual.append(t)
    if atual:
        segmentos.append(atual)
    for seg in segmentos:
        if any(t is e for t in seg):
            return " ".join(t["texto"] for t in seg).strip()
    return e["texto"].strip()


def pegar_texto_linha(itens, rotulos, padrao, margem=45, y_min=0, y_max=1e18,
                      pagina=None, lado="direita", dy=8, gap_max=220):
    """Rotulo -> token-valor -> texto da linha inteira (rotulos em N tokens)."""
    rot = achar_rotulo(itens, rotulos, y_min, y_max, pagina)
    if not rot:
        return None
    anc = _token_valor(itens, rot, padrao, margem, y_min=y_min, y_max=y_max,
                       pagina=pagina, lado=lado)
    if not anc:
        return None
    txt = _linha_de(anc, itens, dy=dy, gap_max=gap_max)
    m = re.search(padrao, txt)
    if m:
        return (m.group(1) if m.lastindex else m.group(0)).strip()
    return txt or None


def pegar_valor(itens, rotulos, padrao, margem=45, y_min=0, y_max=1e18,
                pagina=None, lado="direita"):
    """Rotulo -> valor (token ao lado/abaixo)."""
    e = achar_rotulo(itens, rotulos, y_min, y_max, pagina)
    if not e:
        return None
    return valor_ao_lado(itens, e, padrao, margem, y_min=y_min,
                         y_max=y_max, pagina=pagina, lado=lado)


def pegar_valor_peso(itens, rotulos, padrao, margem=60, y_min=None,
                     y_max=None, pagina=None, dy_abaixo=140, dx_coluna=220):
    """Peso no bloco VOLUMES TRANSPORTADOS: prioriza a COLUNA do rotulo.

    Nesse bloco os rotulos ficam numa fila e cada valor e impresso na fila de
    BAIXO, alinhado com o proprio rotulo (as vezes deslocado ~120px). O
    criterio generico poderia escolher um numero da fila de CIMA (tipicamente a
    inscricao estadual da transportadora) - por isso a coluna manda.
    """
    rot = achar_rotulo(itens, rotulos, y_min or 0, y_max or 1e18, pagina)
    if not rot:
        return None
    x0, y0 = rot["x"], rot["y"]
    abaixo = []
    for e in itens:
        if e is rot or (pagina is not None and e["pagina"] != pagina):
            continue
        if y_min is not None and e["y"] < y_min:
            continue
        if y_max is not None and e["y"] > y_max:
            continue
        dy = e["y"] - y0
        if not 2 < dy <= dy_abaixo:
            continue
        dx = e["x"] - x0
        if abs(dx) > dx_coluna:
            continue
        ct = compacta(e["texto"])
        if any(ct.startswith(r) for r in ROTULOS_EXCLUIR):
            continue
        if not re.search(padrao, e["texto"]):
            continue
        abaixo.append((abs(dx), dy, e))
    if abaixo:
        abaixo.sort(key=lambda t: (t[0], t[1]))
        e = abaixo[0][2]
        m = re.search(padrao, e["texto"])
        valor = (m.group(1) if m.lastindex else m.group(0)).strip()
        log.info("peso: rotulo %r (x=%.0f y=%.0f) -> coluna de baixo %r "
                 "(dx=%.0f dy=%.0f)", rot["texto"], x0, y0, valor,
                 e["x"] - x0, e["y"] - y0)
        return valor
    # plano B: mesma fila do rotulo - mas NUNCA um numero impresso ACIMA dele
    # (nesse bloco, acima dos rotulos fica a inscricao estadual do
    # transportador, que nao e peso)
    abaixo_ou_mesma = [e for e in itens if e["y"] >= rot["y"] - 4.0]
    return valor_ao_lado(abaixo_ou_mesma, rot, padrao, margem, y_min=y_min,
                         y_max=y_max, pagina=pagina, lado="ambos")


def _extrair_pesos_em_linha(itens, rotulos_bruto, rotulos_liquido,
                            y_min=None, y_max=None, pagina=None):
    """Associa os pesos pela ordem X da linha de valores.

    Em alguns DANFEs o valor fica muito deslocado à direita do titulo. A
    proximidade independente então escolhe a primeira coluna para bruto e
    líquido; a associação conjunta conserva a separação das duas colunas.
    """
    bruto = achar_rotulo(itens, rotulos_bruto, y_min or 0, y_max or 1e18,
                         pagina)
    liquido = achar_rotulo(itens, rotulos_liquido, y_min or 0, y_max or 1e18,
                           pagina)
    if not bruto or not liquido or bruto.get("pagina") != liquido.get("pagina"):
        return None
    pagina_ref = bruto.get("pagina")
    y_rot = min(bruto.get("y", 0), liquido.get("y", 0))
    y_lim = max(bruto.get("y", 0), liquido.get("y", 0)) + 150
    x_min = min(bruto.get("x", 0), liquido.get("x", 0)) - 260
    x_max = max(bruto.get("x", 0), liquido.get("x", 0)) + 560
    candidatos = []
    for e in itens:
        if e is bruto or e is liquido or e.get("pagina") != pagina_ref:
            continue
        if y_min is not None and e.get("y", 0) < y_min:
            continue
        if y_max is not None and e.get("y", 0) > y_max:
            continue
        if not (y_rot + 2 <= e.get("y", 0) <= y_lim):
            continue
        if not (x_min <= e.get("x", 0) <= x_max):
            continue
        texto = str(e.get("texto") or "").strip()
        if not re.fullmatch(r"\d[\d.,]*", texto):
            continue
        if re.search(REG_PESO, texto) is None:
            continue
        candidatos.append(e)
    if not candidatos:
        return None

    linhas = []
    for e in sorted(candidatos, key=lambda t: (t.get("y", 0),
                                               t.get("x", 0))):
        if linhas and abs(e.get("y", 0) - linhas[-1][0]) <= 16:
            linhas[-1][1].append(e)
        else:
            linhas.append([e.get("y", 0), [e]])
    for _y, linha in linhas:
        linha = sorted(linha, key=lambda t: t.get("x", 0))
        if len(linha) < 2:
            continue
        valores = []
        for e in linha[:2]:
            m = re.search(REG_PESO, e.get("texto", ""))
            valores.append(m.group(1) if m and m.lastindex else
                           (m.group(0) if m else None))
        if valores[0] and valores[1]:
            log.info("pesos por linha: bruto=%r liquido=%r",
                     valores[0], valores[1])
            return {"peso_bruto": valores[0], "peso_liquido": valores[1]}
    return None


# ---------------------------------------------------------------------------
# Volume em litros (combustiveis nao passam por balanca;  litros != peso)
# ---------------------------------------------------------------------------

RX_NUM_OCR = re.compile(r"^\d[\d.,]*$")
# so estas variantes contam na varredura crua de tokens: exige-se unidade com
# 2+ letras para nao transformar um "L" solto de OCR em volume
_ROTULOS_VOLUME = {"LT", "LTS", "LTR", "LITRO", "LITROS"}


def _valores_num(token):
    """Interpretacoes plausiveis de um token numerico do OCR."""
    vals = []
    v = normalizar_numero(token)
    if v is not None:
        vals.append(v)
    m = re.fullmatch(r"(\d{1,3})[.,](\d{3})", token)
    if m:
        alt = float(f"{m.group(1)}.{m.group(2)}")
        if alt not in vals:
            vals.append(alt)
    m2 = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})*)[.,](\d)", token)
    if m2:
        alt = normalizar_numero(f"{m2.group(1)}.{m2.group(2)}0")
        if alt is not None and alt not in vals:
            vals.append(alt)
    return vals


def _candidatos_numero(valor):
    """Leituras plausiveis de um valor (token OCR cru ou numero normalizado)."""
    if valor is None or isinstance(valor, bool):
        return []
    if isinstance(valor, (int, float)):
        return [float(valor)]
    if not isinstance(valor, str) or not valor.strip():
        return []
    return [float(v) for v in _valores_num(valor.strip())]


def _litros_do_produto(prod):
    """Volume (litros) de UM produto medido em unidade de volume; None se nao."""
    if not isinstance(prod, dict):
        return None
    und = prod.get("unidade")
    if not isinstance(und, str) or und.strip().upper() not in UNIDADES_VOLUME:
        return None
    cands = [c for c in _candidatos_numero(prod.get("quantidade")) if c > 0]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    unit = _candidatos_numero(prod.get("valor_unitario"))
    total = _candidatos_numero(prod.get("valor_total"))
    if unit and total and unit[0] > 0:
        return min(cands, key=lambda q: abs(q * unit[0] - total[0]))
    return min(cands)


def _litros_por_produtos(produtos):
    """Soma o volume (litros) dos produtos medidos em unidade de volume."""
    total = 0.0
    achou = False
    for prod in produtos or []:
        q = _litros_do_produto(prod)
        if q is None:
            continue
        total += q
        achou = True
    return total if achou else None


def _litros_por_itens(itens):
    """Plano B: soma volumes em litros varrendo os tokens crus do OCR."""
    if not itens:
        return None
    total = 0.0
    achou = False
    for e in itens:
        if compacta(e["texto"]).upper() not in _ROTULOS_VOLUME:
            continue
        melhor = None
        for t in itens:
            if t["pagina"] != e["pagina"] or abs(t["y"] - e["y"]) > 14:
                continue
            dx = t["x"] - e["x"]
            if not (0 < dx <= 260):
                continue
            tok = t["texto"].strip()
            if not RX_NUM_OCR.match(tok) or ("." not in tok and "," not in tok):
                continue
            if melhor is None or dx < melhor[0]:
                melhor = (dx, tok)
        if melhor is None:
            continue
        cands = [c for c in _candidatos_numero(melhor[1]) if c > 0]
        if not cands:
            continue
        total += min(cands)
        achou = True
    return total if achou else None


def completar_volume_litros(info, itens):
    """Calcula o VOLUME total em litros e guarda em 'volume_litros'.

    Notas de combustivel nao passam por balanca; o volume fica em coluna
    propria (nunca misturado com peso).
    """
    litros = _litros_por_produtos(info.get("produtos"))
    if litros is None:
        litros = _litros_por_itens(itens)
    info["volume_litros"] = round(litros, 4) if litros else None
    if litros:
        log.info("volume total em litros: %.4f", litros)


# ---------------------------------------------------------------------------
# Campos da nota (Etapa E) - cada campo devolve valor + evidencia
# ---------------------------------------------------------------------------

def cnpjs_do_texto(itens):
    """Todos os CNPJ (14 digitos) e CPF (11) do documento, sem repeticao."""
    achados = []
    for e in itens:
        for m in re.finditer(REG_CNPJ + "|" + REG_CPF, str(e.get("texto") or "")):
            d = re.sub(r"\D", "", m.group(0))
            if d and d not in achados:
                achados.append(d)
    return achados


def uf_do_emitente(itens, secoes=None):
    """UF do emitente, deduzida do endereco do emitente ('Cidade-UF-CEP')."""
    secoes = secoes or {}
    limite = 1e18
    dest = secoes.get("destinatario")
    if dest:
        limite = dest["y"]
    achado = None
    for e in sorted(itens, key=lambda t: (t["pagina"], t["y"])):
        if e["y"] >= limite:
            break
        m = re.search(r"\b([A-Z]{2})\s*[-–]\s*CEP", str(e.get("texto") or ""))
        if m and m.group(1) in UF_POR_CODIGO.values():
            achado = m.group(1)
    return achado


def extrair_numero_nota(itens):
    """Numero da NF lido do campo 'N. da NF' do DANFE.

    Nunca usa protocolo / serie / pedido / lote / IE / valores: aceita apenas o
    valor adjacente ao rotulo 'N°' (ou 'N° 8643' no mesmo token). O confronto
    com o numero embutido na chave de acesso e feito na Etapa F.
    """
    def numero_no_texto(texto):
        txt = str(texto or "").strip()
        # O OCR pode trocar o simbolo N° por � e manter a numeracao com
        # separadores: ``N�. 000.033.744``.
        m = re.fullmatch(
            r"[Nn](?:[°ºoO0�]|[^0-9A-Za-z]{1,5})?[\s.]*"
            r"([0-9][0-9.\s-]{2,15})", txt)
        if m:
            digitos = re.sub(r"\D", "", m.group(1))
            if 3 <= len(digitos) <= 12:
                return digitos
        if re.fullmatch(r"[0-9][0-9.\s-]{2,15}", txt):
            digitos = re.sub(r"\D", "", txt)
            if 3 <= len(digitos) <= 12:
                return digitos
        return None

    ordenados = sorted(itens, key=lambda t: (t["pagina"], t["y"], t["x"]))
    for e in ordenados:
        numero = numero_no_texto(e.get("texto"))
        if numero and str(e.get("texto", "")).lstrip().lower().startswith("n"):
            return numero, {"pagina": e["pagina"], "y": round(e["y"], 1),
                            "x": round(e["x"], 1),
                            "metodo": "rotulo 'N. da NF' no mesmo token"}
    for e in ordenados:
        txt = str(e.get("texto") or "").strip()
        if re.fullmatch(r"[Nn](?:[°ºoO0�]|[^0-9A-Za-z]{1,5})?", txt):
            for candidato in ordenados:
                if candidato is e or candidato.get("pagina") != e.get("pagina"):
                    continue
                if not (e["y"] - 5 <= candidato["y"] <= e["y"] + 100):
                    continue
                if candidato["x"] < e["x"] - 20:
                    continue
                v = numero_no_texto(candidato.get("texto"))
                if v:
                    return v, {"pagina": e["pagina"], "y": round(e["y"], 1),
                               "x": round(e["x"], 1),
                               "metodo": "rotulo 'N. da NF' (valor ao lado)"}
    return None, None


def extrair_serie(itens):
    """Serie da NF pelo rotulo SERIE (aceita 'SERIE1' colado)."""
    for e in sorted(itens, key=lambda t: (t["pagina"], t["y"], t["x"])):
        ct = compacta(e.get("texto"))
        if ct.startswith("serie"):
            m = re.search(r"(\d{1,4})", str(e.get("texto") or ""))
            if m:
                return m.group(1), {"pagina": e["pagina"],
                                    "y": round(e["y"], 1),
                                    "x": round(e["x"], 1),
                                    "metodo": "rotulo SERIE no mesmo token"}
    v = pegar_valor(itens, ["serie"], r"(\d{1,4})", y_max=900)
    if v:
        return v, {"metodo": "rotulo SERIE (valor ao lado)"}
    return None, None


def extrair_emitente(itens, secoes=None):
    """Emitente: CNPJ, razao social, inscricao estadual e UF."""
    emitente = {"cnpj_cpf": None, "cnpj_cpf_formatado": None,
                "razao_social": None, "inscricao_estadual": None, "uf": None}
    primeiro_cnpj = None
    for e in sorted(itens, key=lambda t: (t["pagina"], t["y"], t["x"])):
        m = re.search(REG_CNPJ, str(e.get("texto") or ""))
        if m:
            primeiro_cnpj = m.group(0)
            break
    if primeiro_cnpj:
        emitente["cnpj_cpf"] = re.sub(r"\D", "", primeiro_cnpj)
        emitente["cnpj_cpf_formatado"] = primeiro_cnpj
    cand = [e for e in itens
            if e["y"] < 800 and e["x"] < 1100
            and re.fullmatch(r"[A-Za-zÀ-ú0-9./&\- ]+", e["texto"])
            and re.search(r"S\.?\s*/?\s*A\.?$|L\.?\s*T\.?\s*D\.?\s*A\b|S\.R\.L",
                          e["texto"], re.I)
            and not re.search(r"\d", e["texto"])]
    if cand:
        cand.sort(key=lambda e: e["y"], reverse=True)
        linha = _linha_de(cand[0], itens)
        if (not re.search(r"\d", linha)
                and re.search(r"S\.?\s*/?\s*A\.?$|L\.?\s*T\.?\s*D\.?\s*A\b|S\.R\.L",
                              linha, re.I)):
            emitente["razao_social"] = linha.strip(" .-–—,/")
        else:
            emitente["razao_social"] = cand[0]["texto"].strip(" .-–—,/")
    emitente["inscricao_estadual"] = pegar_valor(
        itens, ["inscricaoestadual"], r"(\d{6,12})", y_max=900)
    emitente["uf"] = uf_do_emitente(itens, secoes)
    return emitente


def extrair_destinatario(itens, secoes=None):
    """Bloco DESTINATARIO/REMETENTE (janela ancorada no titulo do bloco)."""
    secoes = secoes or {}
    janelas = []
    rot_dest = secoes.get("destinatario")
    if rot_dest:
        janelas.append((rot_dest["y"] - 5, rot_dest["y"] + 420))
    janelas.extend(((915, 1230), (780, 1230)))

    dest = {"nome": None, "cnpj_cpf": None, "endereco": None, "municipio": None,
            "uf": None, "cep": None, "pais": None, "telefono": None,
            "inscricao_estadual": None}

    def _em_dest(chamar, *args, **kwargs):
        for y0, y1 in janelas:
            v = chamar(*args, **kwargs, y_min=y0, y_max=y1)
            if v:
                return v
        return None

    dest["nome"] = _em_dest(pegar_texto_linha, itens, ["nomerazaosocial"],
                            r"(.{2,60})", margem=60)
    if not dest["nome"]:
        dest["nome"] = _em_dest(pegar_valor, itens, ["nomerazaosocial"],
                                r"(.{2,60})", margem=60)
    if not dest["nome"] and rot_dest:
        for e in sorted(itens, key=lambda t: (t["y"], t["x"])):
            if not (rot_dest["y"] + 5 < e["y"] <= rot_dest["y"] + 140):
                continue
            if e["x"] > 900:
                continue
            ct = compacta(e["texto"])
            if len(ct) < 3 or not any(c.isalpha() for c in ct):
                continue
            if any(ct.startswith(r) for r in ROTULOS_EXCLUIR):
                continue
            if any(k in ct for k in ("nome", "endereco", "municipio", "cep",
                                     "fone", "inscricao", "natureza", "cnp")):
                continue
            dest["nome"] = e["texto"].strip()
            break
    dest["cnpj_cpf"] = _em_dest(pegar_valor, itens,
                                ["cnpjcpf", "cnpicpf", "cnpjicpf", "cnpi",
                                 "cpfcnpj"],
                                REG_CNPJ + r"|" + REG_CPF, margem=60)
    if not dest["cnpj_cpf"]:
        y0, y1 = janelas[0]
        for e in sorted(itens, key=lambda t: (t["y"], t["x"])):
            if not (y0 <= e["y"] <= y1):
                continue
            m = re.search(REG_CNPJ + r"|" + REG_CPF, str(e.get("texto") or ""))
            if m:
                dest["cnpj_cpf"] = m.group(0)
                break
    dest["endereco"] = _em_dest(pegar_texto_linha, itens, ["endereco"],
                                r"(.{5,90})", margem=60)
    if dest["endereco"]:
        so_digitos = "".join(c for c in dest["endereco"] if c.isdigit())
        letras = "".join(c for c in dest["endereco"] if c.isalpha())
        if not letras and len(so_digitos) >= 6:
            dest["endereco"] = None
        elif (dest.get("nome")
              and compacta(dest["endereco"]) == compacta(dest["nome"])):
            dest["endereco"] = None
    dest["municipio"] = _em_dest(pegar_valor, itens, ["municipio"],
                                 r"([A-Za-zÀ-ú]{3,30})")
    dest["uf"] = _em_dest(pegar_valor, itens, ["uf"], r"([A-Za-zÀ-ú]{2,6})")
    if isinstance(dest["uf"], str) and len(dest["uf"]) >= 2:
        dest["uf"] = re.sub(r"^([A-Z]{2}).*", r"\1", dest["uf"])
    dest["cep"] = _em_dest(pegar_valor, itens, ["cep"],
                           r"(\d{2,3}[\.\-]?\d{3}[\.\-]?\d{3})")
    dest["pais"] = _em_dest(pegar_valor, itens, ["pais"], r"([A-Za-zÀ-ú]{4,15})")
    if isinstance(dest["pais"], str):
        dest["pais"] = re.sub(r"^[A-Z]{2}(?=[A-ZÀ-Ú])", "", dest["pais"])
    dest["telefono"] = _em_dest(pegar_valor, itens, ["fone/fax", "fone"],
                                r"([(]?\d{2,5}[)]?[\d\- ]{5,18})")
    dest["inscricao_estadual"] = _em_dest(pegar_valor, itens,
                                          ["inscricaoestadual"], r"(\d{6,12})")
    return dest


def extrair_transportadora(itens, secoes=None):
    """Bloco TRANSPORTADOR: janela ancorada no titulo (layouts variam muito)."""
    secoes = secoes or {}
    rot = secoes.get("transporte")
    janelas = []
    if rot:
        janelas.append((rot["y"] - 5, rot["y"] + 420))
    janelas.extend(((1450, 1760), (1150, 1500)))

    def _em_janela(chamar, *args, **kwargs):
        for y0, y1 in janelas:
            v = chamar(*args, **kwargs, y_min=y0, y_max=y1)
            if v:
                return v
        return None

    return {
        "razao_social": _em_janela(pegar_valor, itens, ["razaosocial"],
                                   r"(.{3,60})", margem=60),
        "cnpj_cpf": _em_janela(
            pegar_valor, itens, ["cnpj"],
            r"(\d{2,3}\.\d{3}\.\d{3}/\d{3,6}[ -]\d{1,2})", margem=60),
        "placa": _em_janela(
            pegar_valor, itens, ["placadoveiculo", "placadovehiculo"],
            r"([A-Za-z]{2,4}[- ]?[0-9]{1,5}[- ]?[A-Za-z]{1,4}[- ]?[0-9]{0,4})",
            margem=60),
    }


def extrair_pesos(itens, secoes=None):
    """Peso bruto/liquido no bloco VOLUMES TRANSPORTADOS.

    A faixa e delimitada pelas SECOES (titulo do transportador -> titulo da
    tabela de produtos) e o valor e procurado na COLUNA do rotulo. Como plano B
    usam-se janelas mais amplas e, por fim, a pagina inteira.
    """
    secoes = secoes or {}
    ini = (secoes.get("transporte") or {}).get("y")
    fim = (secoes.get("produtos") or {}).get("y")
    janelas = []
    if ini is not None and fim is not None and fim > ini:
        # a faixa da secao termina um pouco ABAIXO do titulo da tabela: nos
        # DANFEs em que o titulo sobe, o valor do peso fica ligeiramente dentro
        janelas.append((ini - 10, fim + 80))
    if ini is not None:
        janelas.append((ini - 10, ini + 560))
    janelas.extend(((1200, 1640), (1640, 1900), (None, None)))

    pesos = {}
    for y0, y1 in janelas:
        conjuntos = _extrair_pesos_em_linha(
            itens, ROTULOS_PESO_BRUTO, ROTULOS_PESO_LIQUIDO,
            y_min=y0, y_max=y1)
        if conjuntos:
            return conjuntos
    for campo, rotulos in (("peso_bruto", ROTULOS_PESO_BRUTO),
                           ("peso_liquido", ROTULOS_PESO_LIQUIDO)):
        valor = None
        for y0, y1 in janelas:
            valor = pegar_valor_peso(itens, rotulos, REG_PESO, margem=60,
                                     y_min=y0, y_max=y1)
            if valor:
                log.info("%s: janela y=%s..%s -> %r", campo, y0, y1, valor)
                break
        if not valor:
            log.warning("%s: NAO encontrado (janelas %s)", campo, janelas)
        pesos[campo] = valor
    return pesos


MARCADORES_FIM_ADICIONAIS = ("cnpj0", "empresa", "geradonosistema",
                             "assinatura", "chegadadata", "saidaddata",
                             "nomecompleto", "cpfrgdoc")


def extrair_dados_adicionais(itens, secoes=None):
    """Dados adicionais na ORDEM DE LEITURA (linha a linha), nao alfabetica."""
    secoes = secoes or {}
    rot = secoes.get("adicionais")
    if not rot:
        return None
    limite_x = None
    for e in itens:
        if "informacoescomplementares" in compacta(e.get("texto")):
            limite_x = e["x"] + 1200.0
            break
    linhas = []
    for e in sorted(itens, key=lambda t: (t["pagina"], t["y"], t["x"])):
        if e["y"] <= rot["y"]:
            continue
        if limite_x is not None and e["x"] > limite_x:
            continue
        ct = compacta(e.get("texto"))
        if ct.startswith("reservadoaofisco"):
            continue
        if any(ct.startswith(m) for m in MARCADORES_FIM_ADICIONAIS):
            break
        if linhas and abs(linhas[-1][0] - e["y"]) <= 8:
            linhas[-1][2].append(e["texto"])
        else:
            linhas.append([e["y"], e["pagina"], [e["texto"]]])
    if not linhas:
        return None
    return " | ".join(" ".join(txt) for _y, _p, txt in linhas)


# ---------------------------------------------------------------------------
# Campos basicos (Etapa E) -> valor + evidencia
# ---------------------------------------------------------------------------

def campos_basicos(itens):
    """Datas, valores, natureza da operacao e protocolo do DANFE."""
    campos = {}

    def registrar(nome, valor, metodo):
        campos[nome] = {"valor": valor,
                        "evidencia": {"metodo": metodo} if metodo else None}

    rotulos_valor_nota = ["valordanota", "valordalanota", "valortotaldanota",
                          "vtotaldanota", "valortotaldanf", "valortotaldanota"]
    rotulos_valor_produtos = ["valortotaldosprodutos", "vtotalprodutos",
                              "valortotalprodutos"]
    valor_nota = pegar_valor(itens, rotulos_valor_nota, REG_VALOR, margem=80)
    metodo = "rotulo 'VALOR TOTAL DA NOTA'"
    if not valor_nota:
        valor_nota = pegar_valor(itens, rotulos_valor_nota, REG_VALOR_TOL,
                                 margem=80)
        metodo = "rotulo 'VALOR TOTAL DA NOTA' (virgula lida como ponto)"
    registrar("valor_da_nota", valor_nota, metodo if valor_nota else "nao lido")
    registrar("valor_total_dos_produtos",
              pegar_valor(itens, rotulos_valor_produtos, REG_VALOR_TOL,
                          margem=80),
              "rotulo 'VALOR TOTAL DOS PRODUTOS'")
    data_emissao = pegar_valor(
        itens, ["datadeemissao", "datadeemisao", "datadaemissao",
                "datadaemisao"], REG_DATA, margem=80)
    if data_emissao:
        data_emissao = re.sub(r"[.]", "/", data_emissao)
    registrar("data_emissao",
              data_emissao,
              "rotulo 'DATA DE EMISSAO'")
    registrar("data_entrada_saida",
              pegar_valor(itens, ["datadeentradasaid", "datadeentradasaida",
                                  "datadeentrada"], REG_DATA, margem=80),
              "rotulo 'DATA DE ENTRADA/SAIDA'")
    registrar("hora_entrada_saida",
              pegar_valor(itens, ["horadeentrada/said", "horadeentrada"],
                          r"\d{2}:\d{2}"),
              "rotulo 'HORA DE ENTRADA/SAIDA'")
    registrar("protocolo_autorizacao",
              pegar_valor(itens, ["protdeautorizacao", "protocolo"],
                          r"(\d{10,20})", y_max=900),
              "rotulo 'PROT. DE AUTORIZACAO'")
    naturaleza = pegar_valor(itens, ["naturezadaoperacao", "natureza"],
                             r"(.{10,90})", margem=70, y_max=900)
    if naturaleza:
        naturaleza = re.split(r"\s+[A-ZÀ-Ú]{2,}[\s(]", naturaleza)[0].strip()
    registrar("natureza_da_operacao", naturaleza,
              "rotulo 'NATUREZA DA OPERACAO'")
    return campos


# ---------------------------------------------------------------------------
# Etapa C a F - montagem do registro da nota
# ---------------------------------------------------------------------------

CAMPOS_NUCLEARES = ["numero_nota", "data_emissao", "valor_da_nota", "serie",
                    "emitente.razao_social", "emitente.cnpj_cpf",
                    "destinatario.nome", "destinatario.cnpj_cpf"]


def extrair_infos(itens, arquivo_rel, dpi=DPI_REFERENCIA):
    """Constroi o dict completo da nota (Etapas C a F).

    Os campos numericos saem ainda CRUS (a normalizacao BR e feita por
    ``normalizar_campos_numericos``) e a procedencia de cada campo prioritario
    fica em ``_auditoria_bruta`` (consumida por ``montar_auditoria``).
    """
    log.info("%s | extraindo campos (itens=%d)", arquivo_rel, len(itens))
    secoes = detectar_secoes(itens)
    paginas = sorted({e["pagina"] for e in itens})

    modelo = "desconhecido"
    if any("danfe" in compacta(e["texto"]) for e in itens):
        modelo = "NF-e (DANFE)"
    elif any("nfe" in compacta(e["texto"]) for e in itens):
        modelo = "NF-e"

    info = {
        "arquivo": arquivo_rel.replace("\\", "/"),
        "caminho_relativo": arquivo_rel.replace("\\", "/"),
        "paginas": len(paginas),
        "chave_de_acesso": None,
        "chave_valida": False,
        "modelo": modelo,
    }

    # ---- campos basicos ---------------------------------------------------
    for nome, dados in campos_basicos(itens).items():
        info[nome] = dados["valor"]
    info["qr"] = next((e["texto"] for e in itens
                       if "http" in e["texto"].lower()), None)

    # ---- numero / serie (lidos do DANFE; conferidos depois com a chave) ---
    numero, ev_numero = extrair_numero_nota(itens)
    serie, ev_serie = extrair_serie(itens)
    info["numero_nota"] = numero
    info["serie"] = serie

    # ---- blocos -----------------------------------------------------------
    emitente = extrair_emitente(itens, secoes)
    destinatario = extrair_destinatario(itens, secoes)
    transportadora = extrair_transportadora(itens, secoes)
    pesos = extrair_pesos(itens, secoes)
    info["emitente"] = emitente
    info["destinatario"] = destinatario
    info["transportadora"] = transportadora
    info["peso_bruto"] = pesos.get("peso_bruto")
    info["peso_liquido"] = pesos.get("peso_liquido")
    info["dados_adicionais"] = extrair_dados_adicionais(itens, secoes)

    # ---- chave de acesso (Etapa E/F, com confirmacao cruzada) ------------
    cnpjs = cnpjs_do_texto(itens)
    ctx = montar_contexto(cnpjs=cnpjs, numero=numero, serie=serie,
                          data_emissao=info.get("data_emissao"),
                          uf_emitente=emitente.get("uf"))
    res_chave = escolher_chave(itens, ctx)
    chave = res_chave["chave"]
    info["chave_de_acesso"] = chave
    info["chave_valida"] = bool(res_chave["valida"])
    info["chave_metodo"] = res_chave["metodo"]
    info["chave_confianca"] = res_chave.get("confianca")
    info["chave_dv_estimado"] = res_chave.get("chave_dv_estimado")
    info["chave_reconstruida"] = res_chave.get("chave_reconstruida")
    info["chave_candidatos"] = [
        {"chave": c.get("chave_base_43") or c["chave"],
         "chave_reconstruida": c.get("chave_com_dv_recalculado"),
         "dv_estimado": c.get("dv_estimado"),
         "dv_valido": (bool(c["checks"].get("dv"))
                       and not c.get("chave_base_43")),
         "dv_estimado_valido": (bool(c.get("chave_base_43"))
                                 and bool(c["checks"].get("dv"))),
         "confirmada": bool(c["valida"]), "score": c["score"],
         "metodo": c.get("metodo"),
         "checks": {k: bool(v) for k, v in (c["checks"] or {}).items()},
         "motivos": c.get("motivos")}
        for c in res_chave["candidatos"][:6]]
    alertas = list(res_chave["alertas"])
    info["_faixas_chave"] = [
        {"origem": f["origem"], "n_digitos": f["n_digitos"],
         "bruto": f["bruto"], "pagina": f["pagina"], "x": f["x"],
         "y": f["y"]} for f in res_chave["faixas"][:6]]
    # Com uma chave parcial de 43 digitos, a base lida ainda permite expor
    # campos estruturais como UF/CNPJ/serie para auditoria. A chave continua
    # invalida e o DV estimado nao e promovido ao campo principal.
    chave_limpa = re.sub(r"\D", "", str(chave or ""))
    chave_para_estrutura = (
        chave if len(chave_limpa) == 44
        else res_chave.get("chave_reconstruida"))
    dec = (decompor_chave(chave_para_estrutura)
           if chave_para_estrutura else None)
    if dec:
        info["chave_uf"] = dec["uf"]
        info["chave_cnpj_emitente"] = dec["cnpj"]
        if not info["emitente"].get("uf") and dec.get("uf"):
            # A UF da chave e evidencia fiscal confiavel do emitente quando o
            # endereco foi fragmentado pelo OCR e nao trouxe o padrao UF-CEP.
            info["emitente"]["uf"] = dec["uf"]
    # numero/serie: se o rotulo falhou, a chave confirmada manda
    if dec and info["chave_valida"]:
        if not info["numero_nota"]:
            info["numero_nota"] = str(dec["numero_int"])
            ev_numero = {"metodo": "numero embutido na chave confirmada"}
        if not info["serie"]:
            info["serie"] = str(int(dec["serie"]))
            ev_serie = {"metodo": "serie embutida na chave confirmada"}
    elif dec and res_chave.get("chave_reconstruida"):
        # Os 43 digitos ja lidos carregam a estrutura fiscal, mas a ausencia
        # do DV impede a confirmacao. Preenche apenas o que estiver ausente e
        # deixa a origem explicitamente marcada para revisao manual.
        if not info["numero_nota"]:
            info["numero_nota"] = str(dec["numero_int"])
            ev_numero = {"metodo": "numero embutido na chave parcial (DV ausente)"}
        if not info["serie"]:
            info["serie"] = str(int(dec["serie"]))
            ev_serie = {"metodo": "serie embutida na chave parcial (DV ausente)"}
    info["numero_nota_normalizado"] = (
        int(re.sub(r"\D", "", str(info["numero_nota"])))
        if info["numero_nota"] else None)
    if isinstance(info["serie"], str):
        m = re.search(r"(\d+)", info["serie"])
        info["serie"] = str(int(m.group(1))) if m else None

    return _montar_produtos_e_auditoria(info, itens, dpi, res_chave, pesos,
                                        numero, serie, ev_numero, ev_serie,
                                        alertas)


def _montar_produtos_e_auditoria(info, itens, dpi, res_chave, pesos, numero,
                                 serie, ev_numero, ev_serie, alertas):
    """Extrai/classifica os produtos e monta a auditoria bruta + alertas."""
    diag_prod = {}
    produtos = extrair_produtos_do_documento(itens, dpi=dpi,
                                             diagnostico=diag_prod)
    info["_diagnostico_produtos"] = diag_prod
    for prod in produtos:
        classif = classificar(prod.get("descricao"), ncm=prod.get("ncm"),
                              codigo=prod.get("codigo"),
                              unidade=prod.get("unidade"))
        prod["descricao_original"] = classif["descricao_original"]
        prod["nome_produto_normalizado"] = classif["nome_produto_normalizado"]
        prod["categoria"] = classif["categoria"]
        prod["subcategoria"] = classif["subcategoria"]
        prod["formulacao"] = classif["formulacao"]
        prod["confianca_classificacao"] = classif["confianca_classificacao"]
        prod["caracteristicas"] = classif["caracteristicas"]
        prod["evidencias_classificacao"] = classif["evidencias"]
        prod["revisao_manual"] = classif["revisao_manual"]
        prod["valores_coerentes"] = bool(prod.pop("_numericos_resolvidos",
                                                 False))
        for a in prod.get("alertas") or []:
            alertas.append(f"item {prod.get('codigo') or '?'}: {a}")
    info["produtos"] = produtos
    log.info("%s | produtos identificados: %d", info.get("arquivo"), len(produtos))

    info["_auditoria_bruta"] = {
        "chave_de_acesso": {
            "valor_original": (res_chave["faixas"][0]["bruto"]
                               if res_chave["faixas"] else None),
            "valor": info.get("chave_de_acesso"),
            "metodo": res_chave["metodo"],
            "confianca": res_chave.get("confianca"),
            "evidencia": ({"pagina": res_chave["faixas"][0]["pagina"],
                           "x": res_chave["faixas"][0]["x"],
                           "y": res_chave["faixas"][0]["y"]}
                          if res_chave["faixas"] else None)},
        "numero_nota": {"valor_original": numero,
                        "valor": info.get("numero_nota"),
                        "metodo": (ev_numero or {}).get("metodo"),
                        "evidencia": ev_numero},
        "serie": {"valor_original": serie, "valor": info.get("serie"),
                  "metodo": (ev_serie or {}).get("metodo"),
                  "evidencia": ev_serie},
        "peso_bruto": {"valor_original": pesos.get("peso_bruto"),
                       "metodo": "coluna do rotulo 'PESO BRUTO'"},
        "peso_liquido": {"valor_original": pesos.get("peso_liquido"),
                         "metodo": "coluna do rotulo 'PESO LIQUIDO'"},
    }
    info["alertas"] = alertas
    completar_volume_litros(info, itens)
    return info


def montar_auditoria(info):
    """Monta o bloco ``auditoria`` (valor original -> normalizado + metodo).

    Consome os auxiliares ``_auditoria_bruta``/``_diagnostico_produtos`` e
    remove-os do registro final.
    """
    brutos = info.pop("_auditoria_bruta", {}) or {}
    diag = info.pop("_diagnostico_produtos", None)
    auditoria = {}
    for campo, dados in brutos.items():
        item = dict(dados)
        item["valor_normalizado"] = info.get(campo)
        auditoria[campo] = item
    auditoria["produtos"] = [
        {"item": i,
         "descricao_original": p.get("descricao_original"),
         "nome_produto_normalizado": p.get("nome_produto_normalizado"),
         "categoria": p.get("categoria"),
         "subcategoria": p.get("subcategoria"),
         "confianca_classificacao": p.get("confianca_classificacao"),
         "valores_coerentes": p.get("valores_coerentes"),
         "evidencia": p.get("evidencia"),
         "alertas": p.get("alertas")}
        for i, p in enumerate(info.get("produtos") or [], 1)]
    auditoria["tabela_produtos"] = diag
    auditoria["faixas_chave"] = info.pop("_faixas_chave", [])
    info["auditoria"] = auditoria
    return info


def _campo_aninhado(info, camino):
    """Le um campo anidado com notacao 'a.b.c'."""
    atual = info
    for parte in camino.split("."):
        if not isinstance(atual, dict):
            return None
        atual = atual.get(parte)
        if atual is None:
            return None
    return atual


def avaliar_completude(info, chave_valida):
    """Decide entre 'completa' e 'parcial' e explica o motivo.

    Regras reavaliadas: alem da chave confirmada e dos campos nucleares, a
    ausencia de produtos, itens sem descricao ou registros duplicados tornam a
    extracao PARCIAL (antes bastava o DV da chave).
    """
    motivos = []
    if not chave_valida:
        motivos.append("chave de acesso nao confirmada (DV e/ou campos)")
    faltantes = [c for c in CAMPOS_NUCLEARES
                 if _campo_aninhado(info, c) in (None, "")]
    if faltantes:
        motivos.append("campos nucleares ausentes: " + ", ".join(faltantes))
    produtos = info.get("produtos")
    if not isinstance(produtos, list) or not produtos:
        motivos.append("nenhum produto identificado")
    else:
        criticos = [a for a in (info.get("alertas") or [])
                    if "sem descricao" in a or "duplicado" in a]
        motivos.extend(criticos)
    if not motivos:
        return "completa", None
    return "parcial", "; ".join(motivos)


# ---------------------------------------------------------------------------
# Persistencia, identificacao provisoria e deduplicacao
# ---------------------------------------------------------------------------

def salvar_json(datos, ruta):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def carregar_json(ruta):
    ruta = Path(ruta)
    if not ruta.exists():
        return {}
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        print(f"!! NAO foi possivel ler o JSON existente ({e}); sera criado do zero. ")
    return {}


def hash_do_arquivo(caminho) -> str | None:
    """SHA-1 do conteudo do PDF (identificacao independente do nome/pasta)."""
    try:
        h = hashlib.sha1()
        with open(caminho, "rb") as f:
            for bloco in iter(lambda: f.read(65536), b""):
                h.update(bloco)
        return h.hexdigest()
    except OSError:
        return None


def chave_do_registro(info) -> str:
    """Chave do registro no JSON.

    Usa a chave de acesso SOMENTE quando ela foi confirmada (DV + campos). Caso
    contrario usa uma identificacao provisoria estavel (arquivo + hash de
    conteudo), de modo que uma chave nao validada nunca vire identificador
    unico nem crie registros duplicados entre execucoes.
    """
    if info.get("chave_valida") and info.get("chave_de_acesso"):
        return str(info["chave_de_acesso"])
    base = info.get("id_documento") or info.get("caminho_relativo") \
        or info.get("arquivo") or "documento"
    return f"ARQ-{base}"


def procurar_registro(datos, info):
    """Localiza um registro ja existente para o MESMO documento.

    Compara, em ordem: id_documento, hash do conteudo, caminho relativo e, por
    fim, a chave de acesso confirmada. Evita que novas execucoes criem versoes
    duplicadas da mesma nota.
    """
    alvo_id = info.get("id_documento")
    alvo_hash = info.get("hash_arquivo")
    caminhos = {str(info.get("caminho_relativo") or "").replace("\\", "/"),
                str(info.get("arquivo") or "").replace("\\", "/")}
    chave = info.get("chave_de_acesso") if info.get("chave_valida") else None
    for k, reg in (datos or {}).items():
        if not isinstance(reg, dict):
            continue
        if alvo_id and reg.get("id_documento") == alvo_id:
            return k
        if alvo_hash and reg.get("hash_arquivo") == alvo_hash:
            return k
        caminho_reg = str(reg.get("caminho_relativo")
                          or reg.get("arquivo") or "").replace("\\", "/")
        if caminho_reg and caminho_reg in caminhos:
            return k
        if chave and reg.get("chave_valida") and reg.get("chave_de_acesso") == chave:
            return k
    return None


def _vazio(valor) -> bool:
    if valor is None:
        return True
    if isinstance(valor, str):
        return not valor.strip()
    if isinstance(valor, (list, dict)):
        return len(valor) == 0
    return False


CAMPOS_NAO_PRESERVAVEIS = ("historico", "alertas", "alertas_por_item",
                           "chave_candidatos", "auditoria",
                           "campos_preservados", "status_extracao",
                           "motivo_extracao_parcial", "revisao_manual",
                           # a chave/validade SEMPRE vem da nova validacao: a
                           # anterior (nao confirmada) fica no historico e nos
                           # candidatos, nunca no campo principal
                           "chave_de_acesso", "chave_valida", "chave_metodo",
                           "chave_confianca")


def fundir_registro(antigo, novo):
    """Mescla o novo registro com um anterior do MESMO documento.

    Nunca apaga informacao valida: campos que ficaram vazios na nova extracao
    e que existiam antes sao preservados e registrados em
    ``campos_preservados`` (com alerta). Mudancas de chave ficam no
    ``historico``. Devolve ``(registro, alteracoes)``.
    """
    if not isinstance(antigo, dict):
        return novo, []
    resultado = dict(novo)
    preservados = []
    for campo, valor_antigo in antigo.items():
        if campo in CAMPOS_NAO_PRESERVAVEIS:
            continue
        if campo not in resultado:
            resultado[campo] = valor_antigo
            preservados.append(campo)
        elif _vazio(resultado[campo]) and not _vazio(valor_antigo):
            resultado[campo] = valor_antigo
            preservados.append(campo)

    # produtos: preserva cada item anterior quando o novo nao o recupera
    antigos_prod = antigo.get("produtos")
    novos_prod = resultado.get("produtos")
    if isinstance(antigos_prod, list) and antigos_prod:
        if not isinstance(novos_prod, list) or len(novos_prod) < len(antigos_prod):
            if not novos_prod:
                resultado["produtos"] = antigos_prod
                preservados.append("produtos")
            else:
                resultado["produtos_anteriores"] = antigos_prod
                preservados.append("produtos_anteriores")

    alteracoes = []
    historico = list(antigo.get("historico") or [])
    if antigo.get("chave_de_acesso") != novo.get("chave_de_acesso"):
        alteracoes.append(
            f"chave {antigo.get('chave_de_acesso')} -> "
            f"{novo.get('chave_de_acesso')}")
        historico.append({
            "chave_anterior": antigo.get("chave_de_acesso"),
            "chave_nova": novo.get("chave_de_acesso"),
            "motivo": "nova extracao com validacao cruzada da chave"})
        # a chave anterior NAO e apagada: fica registrada como candidata legada
        antiga = antigo.get("chave_de_acesso")
        if antiga:
            candidatos = list(resultado.get("chave_candidatos") or [])
            candidatos.append({
                "chave": antiga, "dv_valido": None, "confirmada": False,
                "score": None, "legado": True,
                "metodo": "chave da extracao anterior (nao confirmada)"})
            resultado["chave_candidatos"] = candidatos
    if preservados:
        resultado["campos_preservados"] = sorted(set(
            list(antigo.get("campos_preservados") or []) + preservados))
        resultado["alertas"] = list(resultado.get("alertas") or []) + [
            "campos preservados de extracao anterior: "
            + ", ".join(sorted(set(preservados)))]
        resultado["revisao_manual"] = True
    if historico:
        resultado["historico"] = historico
    return resultado, alteracoes


# ---------------------------------------------------------------------------
# Processamento de um PDF (Etapas A a F)
# ---------------------------------------------------------------------------

ROTULOS_CHAVE_ACESSO = ("chavedeacesso", "chavedeaceso", "chavedacesso",
                        "chaveacesso", "cnavedencesso", "chavedeacessao")


def _reler_chave(caminho, itens, info, engine, dpi):
    """Nova leitura ampliada da faixa da chave + revalidacao (Etapa A/F).

    So e tentada quando a chave NAO foi confirmada e o texto veio de OCR. A
    decisao continua sendo do validador: os novos digitos precisam passar no DV
    E conferir com CNPJ/numero/serie/UF/data do documento.

    Quando o OCR NAO leu nenhuma faixa longa (a chave inteira caiu), a nova
    leitura e ancorada no rotulo 'CHAVE DE ACESSO' - e, na falta dele, na faixa
    superior da pagina, onde a chave e impressa no DANFE.
    """
    if engine is None:
        return info
    faixas = info.get("_faixas_chave") or []
    bandas = []
    for f in faixas[:3]:
        bandas.append((f["pagina"], f["y"]))
    if not bandas:
        rot = achar_rotulo(itens, ROTULOS_CHAVE_ACESSO)
        if rot:
            bandas.append((rot["pagina"], rot["y"]))
        if itens:
            bandas.append((sorted(itens, key=lambda t: t["y"])[0]["pagina"],
                           360.0))
    for pagina, y in bandas:
        try:
            novos = reler_regiao(caminho, pagina, y - 90, y + 90, engine,
                                 dpi=dpi)
        except Exception as erro:  # noqa: BLE001
            log.warning("%s | falha na nova leitura da chave: %s",
                        info.get("arquivo"), erro)
            continue
        if not novos:
            continue
        itens2 = [e for e in itens
                  if not (e["pagina"] == pagina and abs(e["y"] - y) <= 110)]
        itens2.extend(novos)
        ctx = montar_contexto(cnpjs=cnpjs_do_texto(itens),
                              numero=info.get("numero_nota"),
                              serie=info.get("serie"),
                              data_emissao=info.get("data_emissao"),
                              uf_emitente=(info.get("emitente") or {}).get("uf"))
        res = escolher_chave(itens2, ctx)
        if not (res["chave"] and res["valida"]):
            continue
        dec = decompor_chave(res["chave"])
        info["chave_de_acesso"] = res["chave"]
        info["chave_valida"] = True
        info["chave_metodo"] = ("nova leitura ampliada da faixa da chave ("
                                + str(res.get("metodo")) + ")")
        info["chave_confianca"] = res.get("confianca")
        info["chave_candidatos"] = [
            {"chave": c["chave"], "dv_valido": bool(c["checks"].get("dv")),
             "confirmada": bool(c["valida"]), "score": c["score"],
             "metodo": c.get("metodo"), "checks": c.get("checks"),
             "motivos": c.get("motivos")}
            for c in res["candidatos"][:6]]
        info["chave_uf"] = dec["uf"]
        info["chave_cnpj_emitente"] = dec["cnpj"]
        info["alertas"] = [a for a in info.get("alertas") or []
                           if "chave" not in a.lower()]
        bruto = (info.get("_auditoria_bruta") or {}).get("chave_de_acesso")
        if isinstance(bruto, dict):
            bruto.update({"valor": res["chave"], "metodo": info["chave_metodo"],
                          "confianca": res.get("confianca")})
        log.info("%s | chave recuperada por nova leitura: %s",
                 info.get("arquivo"), res["chave"])
        return info
    info["alertas"] = list(info.get("alertas") or []) + [
        "nova leitura ampliada da faixa da chave nao confirmou a chave"]
    return info


def processar_pdf(caminho, raiz, engine=None, dpi=DPI_REFERENCIA,
                  tentar_reler=True, coletor_texto=None,
                  incluir_texto_ocr=True, forcar_ocr=False):
    """Processa um PDF: (info, chave_registro, chave_valida, motivo, revision).

    ``coletor_texto`` (dict opcional) recebe a leitura bruta
    (``itens``/``origem``/``diagnostico``/``dpi``) para que o orquestrador possa
    gravar o JSON externo do texto OCR sem depender do campo ``texto_ocr``.

    ``incluir_texto_ocr=False`` mantem o JSON acumulador enxuto (o texto passa a
    ficar somente no arquivo externo ``ocr_textos.json``).
    """
    rel = str(Path(caminho).relative_to(raiz))
    log.info("%s | inicio de extracao", rel)

    itens, origem, diag_leitura = ler_documento(caminho, engine, dpi,
                                                forcar_ocr=forcar_ocr)
    if coletor_texto is not None:
        coletor_texto.clear()
        coletor_texto.update({
            "itens": itens or [],
            "origem": origem,
            "diagnostico": diag_leitura,
            "dpi": dpi,
            "arquivo": rel,
        })
    if not itens:
        log.warning("%s | nao foi possivel extrair texto nem OCR do PDF", rel)
        return (None, None, False,
                "nao foi possivel extrair texto nem OCR do PDF", [])
    log.info("%s | origem=%s itens=%d qualidade=%s", rel, origem, len(itens),
             diag_leitura.get(origem))

    hash_arquivo = hash_do_arquivo(caminho)
    info = extrair_infos(itens, rel, dpi=dpi)
    info["origem_texto"] = origem
    info["hash_arquivo"] = hash_arquivo
    info["id_documento"] = f"{Path(rel).stem}-{str(hash_arquivo)[:12]}"
    info["_diagnostico_leitura"] = diag_leitura

    # ---- normalizacao numerica BR ('.' milhar, ',' decimal) --------------
    revision = normalizar_campos_numericos(info)
    if not info.get("valor_da_nota"):
        totais = [p.get("valor_total") for p in (info.get("produtos") or [])
                  if isinstance(p.get("valor_total"), (int, float))]
        if len(totais) == 1:
            info["valor_da_nota"] = totais[0]
            log.info("%s | valor_da_nota recuperado do total do produto", rel)

    # ---- Etapa F: consistencias cruzadas ---------------------------------
    consistencia = validar_consistencia(info)
    info["alertas"] = list(dict.fromkeys(
        list(info.get("alertas") or []) + consistencia["alertas"]))
    info["peso_estimado_kg"] = consistencia["peso_estimado_kg"]
    info["alertas_por_item"] = consistencia["por_produto"]

    # ---- recuperacao: nova leitura da faixa da chave ---------------------
    if (tentar_reler and engine is not None and origem == "ocr"
            and not info.get("chave_valida")):
        info = _reler_chave(caminho, itens, info, engine, dpi)
        if info.get("chave_valida"):
            consistencia = validar_consistencia(info)
            info["alertas"] = list(dict.fromkeys(
                list(info.get("alertas") or []) + consistencia["alertas"]))
            info["peso_estimado_kg"] = consistencia["peso_estimado_kg"]
            info["alertas_por_item"] = consistencia["por_produto"]

    # ---- status + revisao manual -----------------------------------------
    status, motivo = avaliar_completude(info, info.get("chave_valida"))
    info["status_extracao"] = status
    if motivo:
        info["motivo_extracao_parcial"] = motivo
        log.warning("%s | extracao PARCIAL -> %s", rel, motivo)
    else:
        log.info("%s | extracao COMPLETA", rel)
    info["revisao_manual"] = bool(info.get("alertas")) or any(
        (p or {}).get("revisao_manual") for p in (info.get("produtos") or []))

    # ---- auditoria + texto do OCR ----------------------------------------
    montar_auditoria(info)
    info.pop("_diagnostico_leitura", None)
    if incluir_texto_ocr:
        ent = sorted(itens, key=lambda e: (e["pagina"], e["y"], e["x"]))
        info["texto_ocr"] = "\n".join(
            f"[p{e['pagina']} y={e['y']:.0f} x={e['x']:.0f}] {e['texto']}"
            for e in ent)

    chave_registro = chave_do_registro(info)
    log.info("%s | registro=%s produtos=%d status=%s revisao=%s", rel,
             chave_registro, len(info.get("produtos") or []), status,
             info["revisao_manual"])
    return (info, chave_registro, bool(info.get("chave_valida")), None,
            revision)


# ---------------------------------------------------------------------------
# Linha de comando
# ---------------------------------------------------------------------------

def main(argv=None):
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass
    parser = argparse.ArgumentParser(
        description="Extrai chaves de acesso e informacao de notas fiscais "
                    "(PDF -> JSON).")
    parser.add_argument("--raiz", default=None,
                        help="Pasta raiz a percorrer (por omissao: a do script).")
    parser.add_argument("--json", dest="json_path",
                        default="notas_fiscales.json",
                        help="Arquivo JSON acumulador (por omissao: "
                             "notas_fiscales.json).")
    parser.add_argument("--dpi", type=int, default=300,
                        help="Resolucao para OCR (por omissao: 300).")
    parser.add_argument("--max-side-len", type=int,
                        default=int(MAX_SIDE_LEN_PADRAO),
                        help="Maior lado da imagem no OCR, em px "
                             f"(por omissao: {int(MAX_SIDE_LEN_PADRAO)}; o "
                             "padrao interno do RapidOCR e 2000).")
    parser.add_argument("--text-score", type=float,
                        default=float(TEXT_SCORE_PADRAO),
                        help="Confianca minima do texto reconhecido "
                             f"(por omissao: {TEXT_SCORE_PADRAO}).")
    parser.add_argument("--forcar-ocr", action="store_true",
                        help="Roda OCR mesmo quando o PDF tem texto nativo.")
    parser.add_argument("--sem-texto-ocr", action="store_true",
                        help="NAO gravar o campo texto_ocr no JSON "
                             "acumulador.")
    parser.add_argument("--so-novas", action="store_true",
                        help="NAO atualizar registros ja existentes no JSON.")
    parser.add_argument("--sem-ocr", action="store_true",
                        help="NAO usar OCR (so PDFs com texto embebido).")
    parser.add_argument("--log", dest="log_path", default=None,
                        help="Arquivo de log de rastreio (por omissao: "
                             "rastreio_extracao.log na raiz).")
    args = parser.parse_args(argv)

    configurar_log(args.log_path)
    log.info("==== INICIO DA EXTRACAO PDF->JSON ====")

    raiz = (Path(args.raiz).resolve() if args.raiz
            else Path(__file__).resolve().parent.parent)
    json_path = Path(args.json_path)
    if not json_path.is_absolute():
        json_path = raiz / json_path

    pdfs = sorted(raiz.rglob("*.pdf"))
    print("=" * 78)
    print(" EXTRACAO DE NOTAS FISCAIS (PDF -> JSON)")
    print(f" Raiz: {raiz}")
    print(f" JSON: {json_path}")
    print(f" PDFs encontrados: {len(pdfs)}")
    print("=" * 78)
    log.info("configuracao: raiz=%s json=%s pdfs=%d",
             raiz, json_path, len(pdfs))

    if not pdfs:
        print("NAO ha arquivos PDF na raiz nem subpastas.")
        return

    datos = carregar_json(json_path)
    engine = None if args.sem_ocr else obter_engine_ocr(
        max_side_len=args.max_side_len, text_score=args.text_score)

    contadores = {"inseridas": 0, "atualizadas": 0, "sem_alteracao": 0,
                  "parciais": 0, "falhas": 0}
    fallos, parciales, revision_total, migrados = [], [], [], []

    for i, pdf in enumerate(pdfs, 1):
        rel = str(pdf.relative_to(raiz))
        print("-" * 78)
        print(f"[{i}/{len(pdfs)}] Processando: {rel}")
        try:
            info, chave_reg, ok, motivo, revision = processar_pdf(
                pdf, raiz, engine, args.dpi,
                incluir_texto_ocr=not args.sem_texto_ocr,
                forcar_ocr=args.forcar_ocr)
        except Exception as e:  # noqa: BLE001
            info = chave_reg = ok = None
            motivo = f"erro inesperado: {e}"
            revision = []
            traceback.print_exc()
            log.error("%s | ERRO inesperado ao processar: %s", rel, e,
                      exc_info=True)

        if not info:
            fallos.append((rel, motivo))
            contadores["falhas"] += 1
            print(f"    >> NAO foi possivel processar -> {motivo}")
            log.error("%s | NAO processado -> %s", rel, motivo)
            continue
        revision_total.extend(revision)
        _relatar_nota(info, chave_reg, ok)
        alvo = _persistir_nota(datos, info, chave_reg, json_path, args,
                               contadores, parciales, migrados)
        if alvo is None:
            continue

    imprimir_resumo(pdfs, datos, contadores, fallos, parciales, migrados,
                    json_path, raiz, revision_total)


def _relatar_nota(info, chave_reg, ok):
    """Imprime, para o console, o resumo de um registro extraido."""
    print(f"    >> Registro no JSON : {chave_reg}")
    print(f"    >> Chave de acesso  : {info.get('chave_de_acesso')}")
    print(f"    >> Chave confirmada : {'SI' if ok else 'NAO'}"
          f" (metodo: {info.get('chave_metodo')})")
    print(f"    >> Status extracao  : "
          f"{str(info.get('status_extracao')).upper()}")
    print(f"    >> Produtos         : {len(info.get('produtos') or [])}")
    for prod in info.get("produtos") or []:
        print(f"         - {prod.get('descricao_original')}"
              f" | {prod.get('nome_produto_normalizado')}"
              f" | {prod.get('categoria')}/{prod.get('subcategoria')}"
              f" | qtde={prod.get('quantidade')} {prod.get('unidade') or ''}")
    if info.get("alertas"):
        print(f"    >> Alertas ({len(info['alertas'])}): "
              + " | ".join(info["alertas"]))
    if not ok:
        print("    >> AVISO: chave nao confirmada; dados guardados como "
              "PARCIAIS (revisar)")


def _persistir_nota(datos, info, chave_reg, json_path, args, contadores,
                    parciales, migrados):
    """Grava o registro no JSON aplicando deduplicacao e preservacao de dados."""
    alvo = procurar_registro(datos, info)
    if args.so_novas and (alvo is not None or chave_reg in datos):
        print("    >> Registro ja existe no JSON -> omitido (--so-novas)")
        contadores["sem_alteracao"] += 1
        log.info("%s | registro existente -> omitido (--so-novas)",
                 info.get("arquivo"))
        return False
    antigo = datos.get(alvo) if alvo is not None else None
    if antigo is None:
        antigo = datos.get(chave_reg)
    registro, alteracoes = fundir_registro(antigo, info)
    sem_alteracao = (antigo is not None and registro == antigo)
    datos[chave_reg] = registro
    if alvo is not None and alvo != chave_reg:
        datos.pop(alvo, None)
        migrados.append((info.get("arquivo"), alvo, chave_reg))
        print(f"    >> Registro MIGRADO: {alvo} -> {chave_reg}")
        log.info("%s | registro migrado %s -> %s", info.get("arquivo"),
                 alvo, chave_reg)
    if sem_alteracao:
        print("    >> OK: sem alteracao (informacao identica)")
        contadores["sem_alteracao"] += 1
    elif antigo is not None:
        print("    >> OK: registro ATUALIZADO")
        contadores["atualizadas"] += 1
    else:
        print("    >> OK: registro NOVO")
        contadores["inseridas"] += 1
    for alteracao in alteracoes:
        print(f"       alteracao: {alteracao}")
    if info.get("status_extracao") != "completa":
        contadores["parciais"] += 1
        parciales.append((info.get("arquivo"),
                          info.get("motivo_extracao_parcial")))
    salvar_json(datos, json_path)
    print(f"    >> JSON salvado em {json_path}")
    return True


def imprimir_resumo(pdfs, datos, contadores, fallos, parciales, migrados,
                    json_path, raiz, revision_total):
    """Resumo final da execucao (console + log)."""
    print()
    print("=" * 78)
    print(" RESUMO FINAL")
    print("=" * 78)
    print(f"  PDFs encontrados        : {len(pdfs)}")
    print(f"  Registros NOVOS         : {contadores['inseridas']}")
    print(f"  Registros ATUALIZADOS   : {contadores['atualizadas']}")
    print(f"  Sem alteracao           : {contadores['sem_alteracao']}")
    print(f"  Parciais (revisar)      : {contadores['parciais']}")
    print(f"  Falhas / sem chave      : {contadores['falhas']}")
    print(f"  Registros migrados      : {len(migrados)}")
    log.info("RESUMO: pdfs=%d novos=%d atualizados=%d sem_alteracao=%d "
             "parciais=%d falhas=%d migrados=%d",
             len(pdfs), contadores["inseridas"], contadores["atualizadas"],
             contadores["sem_alteracao"], contadores["parciais"],
             contadores["falhas"], len(migrados))
    if migrados:
        print("-" * 78)
        print(" Registros migrados (identificacao trocada sem perder dados):")
        for arquivo, antigo_k, novo_k in migrados:
            print(f"  - {arquivo}: {antigo_k} -> {novo_k}")
    if parciales:
        print("-" * 78)
        print(" Detalhe dos registros PARCIAIS (revisar):")
        for arquivo, motivo in parciales:
            print(f"  - {arquivo}")
            print(f"      motivo: {motivo}")
    if fallos:
        print("-" * 78)
        print(" Detalhe dos PDFs nao processados:")
        for arquivo, motivo in fallos:
            print(f"  - {arquivo}")
            print(f"      motivo: {motivo}")
    print("=" * 78)
    print(f"JSON final: {json_path}  ({len(datos)} registros)")
    log.info("==== FIM DA EXTRACAO (JSON final: %s, %d registros) ====",
             json_path, len(datos))
    if revision_total:
        reporte_path = raiz / "reporte_normalizacion.txt"
        n_anom = generar_reporte(revision_total, reporte_path)
        print("-" * 78)
        print(f" REPORTE DE NORMALIZACAO NUMERICA: {reporte_path}")
        print(f"   Valores procesados : {len(revision_total)}")
        print(f"   Anomalias a revisar: {n_anom}")


if __name__ == "__main__":
    main()

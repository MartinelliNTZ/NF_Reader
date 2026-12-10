# -*- coding: utf-8 -*-
"""Validacao fiscal e de consistencia para NF-e / DANFE.

Responsabilidades
-----------------
1. **Chave de acesso (44 digitos)** - validacao ESTRUTURAL e CONTEXTUAL:
   tamanho, digito verificador (modulo 11), codigo da UF, ano/mes, CNPJ do
   emitente, modelo do documento, serie e numero da NF embutidos. A chave so
   e aceita quando ha CONFIRMACAO CRUZADA com os demais campos da nota.

2. **Numero da NF** - separacao de protocolo / serie / pedido / lote / IE e
   confronto com o ``nNF`` embutido na chave.

3. **Consistencias** - pesos (bruto x liquido x quantidade), multiplicacao
   quantidade x valor unitario, soma dos itens x total da nota, duplicidade de
   itens, conversao tonelada -> kg e itens sem identificacao confiavel.

Principio: **nenhum digito e alterado apenas para o DV passar**. O digito
verificador pode ser calculado quando os 43 primeiros digitos aparecem
integralmente, mas fica separado como evidencia de auditoria; o campo
principal preserva exatamente os 43 digitos lidos e continua invalido ate que
o DV seja lido. As unicas recuperacoes admitidas sao:
    a) confusoes tipicas de OCR (O/0, I/1, S/5, B/8, Z/2, G/6, '/1') sao
       desfeitas NO TEXTO LIDO, preservando os digitos originais como
       candidatos auditaveis.
Sem isso, a chave fica ``chave_valida = False`` com os candidatos guardados.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Tabelas oficiais (reduzidas ao que a validacao necessita)
# ---------------------------------------------------------------------------

# Codigo IBGE da UF -> sigla (a chave carrega o codigo do EMITENTE)
UF_POR_CODIGO = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP",
    "17": "TO", "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB",
    "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
    "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
    "51": "MT", "52": "GO", "53": "DF",
}

MODELO_NFE = "55"

# Confusoes tipicas de OCR entre letras e digitos.
CONFUSOES_OCR = {"O": "0", "o": "0", "Q": "0", "D": "0",
                 "I": "1", "l": "1", "i": "1", "|": "1", "'": "1", "\u2019": "1",
                 "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2",
                 "G": "6", "g": "6", "T": "7"}

# Caracteres aceitos ao recortar uma faixa candidata a chave no OCR. Alguns
# motores devolvem a chave como um unico token com espacos/pontos/barras entre
# blocos (ex.: ``2120 1092 6606 ...``), por isso os separadores fazem parte da
# faixa, mas nunca sao convertidos em digitos.
_RX_FAIXA_CHAVE = re.compile(
    r"[0-9OoQDIli|'’SsBZzGgT]"
    r"(?:[\s.,/|丨_\-]*[0-9OoQDIli|'’SsBZzGgT]){29,}"
)
_RX_BLOCO_CHAVE = re.compile(
    r"[0-9OoQDIli|'’SsBZzGgT][0-9OoQDIli|'’SsBZzGgT\s.,/|丨_\-]*"
)


# ---------------------------------------------------------------------------
# Modulo 11
# ---------------------------------------------------------------------------

def dv_mod11(base43: str) -> str | None:
    """Digito verificador da chave de acesso (base de 43 digitos)."""
    if not base43 or len(base43) != 43 or not base43.isdigit():
        return None
    soma = 0
    peso = 2
    for d in reversed(base43):
        soma += int(d) * peso
        peso = peso + 1 if peso < 9 else 2
    resto = soma % 11
    dv = 11 - resto
    if dv >= 10:
        dv = 0
    return str(dv)


def validar_dv(chave: str) -> bool:
    """True quando a chave tem 44 digitos e o DV confere."""
    if not isinstance(chave, str):
        return False
    chave = re.sub(r"\D", "", chave)
    if len(chave) != 44:
        return False
    dv = dv_mod11(chave[:43])
    return dv == chave[43]


# ---------------------------------------------------------------------------
# Decomposicao / validacao estrutural
# ---------------------------------------------------------------------------

def decompor_chave(chave: str) -> dict | None:
    """Separa a chave em seus campos (layout oficial da NF-e)."""
    if not isinstance(chave, str):
        return None
    chave = re.sub(r"\D", "", chave)
    if len(chave) != 44:
        return None
    ano = int(chave[2:4])
    mes = int(chave[4:6])
    return {
        "cuf": chave[0:2],
        "uf": UF_POR_CODIGO.get(chave[0:2]),
        "aamm": chave[2:6],
        "ano": 2000 + ano if ano <= 50 else 1900 + ano,
        "mes": mes if 1 <= mes <= 12 else None,
        "cnpj": chave[6:20],
        "cnpj_formatado": formatar_cnpj(chave[6:20]),
        "modelo": chave[20:22],
        "serie": chave[22:25],
        "numero": chave[25:34],
        "numero_int": int(chave[25:34]),
        "tp_emis": chave[34:35],
        "cnf": chave[35:43],
        "dv": chave[43],
    }


def formatar_cnpj(digitos: str) -> str | None:
    d = re.sub(r"\D", "", str(digitos or ""))
    if len(d) != 14:
        return None
    return f"{d[0:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:14]}"



# ---------------------------------------------------------------------------
# Coleta de faixas candidatas no texto do OCR
# ---------------------------------------------------------------------------

ROTULOS_CHAVE_COMPACTOS = (
    "chavedeacesso", "chavedeacess", "chavedacesso", "chavedeaceso",
    "chiavedeacessos", "c1iavedeacess", "chavedeacesso5", "chavedeacesso",
)


def _eh_rotulo_chave(texto: str) -> bool:
    ct = "".join(c for c in str(texto).lower() if c.isalnum())
    return any(ct.startswith(r) or r in ct for r in ROTULOS_CHAVE_COMPACTOS)


def _digitos_de_faixa(bruto: str) -> tuple:
    """Converte uma faixa bruta do OCR em digitos, desfazendo confusoes.

    Devolve (digitos, houve_correcao). Ex.: "5'2207..." -> "512207...".
    """
    digitos = []
    corrigiu = False
    for c in bruto:
        if c.isdigit():
            digitos.append(c)
        elif c in CONFUSOES_OCR:
            digitos.append(CONFUSOES_OCR[c])
            corrigiu = True
    return "".join(digitos), corrigiu


def faixas_candidatas(itens) -> list:
    """Recorta do OCR as faixas que podem conter a chave de acesso.

    Prioriza as faixas vizinhas do rotulo "CHAVE DE ACESSO"; em seguida varre
    os demais tokens com faixa longa (>= 30 caracteres de digitos/confusoes).
    Cada faixa guarda a posicao da evidencia para auditoria.
    """
    if not itens:
        return []
    faixas = []
    vistos = set()

    def registrar(token, origem, extra=""):
        for m in _RX_FAIXA_CHAVE.finditer(str(token.get("texto") or "")):
            bruto = m.group(0)
            if bruto in vistos:
                continue
            vistos.add(bruto)
            digitos, corrigiu = _digitos_de_faixa(bruto)
            if len(digitos) < 30:
                continue
            faixas.append({
                "bruto": bruto, "digitos": digitos,
                "n_digitos": len(digitos), "origem": origem,
                "corrigiu_ocr": corrigiu, "pagina": token.get("pagina"),
                "x": token.get("x"), "y": token.get("y"), "extra": extra,
            })

    def registrar_blocos_vizinhos(rotulo):
        """Reconstrói uma chave que chegou em vários tokens do OCR.

        A chave costuma ficar numa linha única logo abaixo de ``CHAVE DE
        ACESSO``. O agrupamento usa página, proximidade vertical e ordem X;
        depois a validação estrutural/DV elimina sequências numéricas que
        sejam CNPJ, protocolo ou valores da nota.
        """
        candidatos = []
        for t in ordenados:
            if t.get("pagina") != rotulo.get("pagina"):
                continue
            dy = t.get("y", 0) - rotulo.get("y", 0)
            dx = t.get("x", 0) - rotulo.get("x", 0)
            if dy < 8 or dy > 170 or dx < -900 or dx > 1700:
                continue
            texto = str(t.get("texto") or "").strip()
            if not texto or not _RX_BLOCO_CHAVE.fullmatch(texto):
                continue
            digitos, _ = _digitos_de_faixa(texto)
            if not (1 <= len(digitos) <= 16):
                continue
            candidatos.append(t)

        if not candidatos:
            return
        # A linha da chave pode ter tokens com y levemente diferentes. Formam
        # um grupo somente tokens que permanecem na mesma faixa horizontal.
        grupos = []
        for t in sorted(candidatos, key=lambda e: (e.get("y", 0),
                                                   e.get("x", 0))):
            colocado = False
            for grupo in grupos:
                if abs(t.get("y", 0) - grupo[-1].get("y", 0)) <= 24:
                    grupo.append(t)
                    colocado = True
                    break
            if not colocado:
                grupos.append([t])

        for grupo in grupos:
            linha = sorted(grupo, key=lambda e: e.get("x", 0))
            sequencia = []
            ultimo_x1 = None
            for t in linha:
                x = t.get("x", 0)
                x1 = t.get("x1", x)
                if (sequencia and ultimo_x1 is not None
                        and x - ultimo_x1 > 420):
                    registrar({
                        "texto": " ".join(str(e.get("texto") or "")
                                           for e in sequencia),
                        "pagina": rotulo.get("pagina"),
                        "x": sequencia[0].get("x"),
                        "y": sum(e.get("y", 0) for e in sequencia)
                        / len(sequencia),
                    }, "rotulo-blocos", extra=str(rotulo.get("texto")))
                    sequencia = []
                sequencia.append(t)
                ultimo_x1 = x1
            if sequencia:
                registrar({
                    "texto": " ".join(str(e.get("texto") or "")
                                       for e in sequencia),
                    "pagina": rotulo.get("pagina"),
                    "x": sequencia[0].get("x"),
                    "y": sum(e.get("y", 0) for e in sequencia)
                    / len(sequencia),
                }, "rotulo-blocos", extra=str(rotulo.get("texto")))

    ordenados = sorted(itens, key=lambda t: (t.get("pagina", 1),
                                             t.get("y", 0), t.get("x", 0)))
    rotulos = [t for t in ordenados if _eh_rotulo_chave(t.get("texto", ""))]
    for rot in rotulos:
        registrar(rot, "rotulo")
        registrar_blocos_vizinhos(rot)
        for t in ordenados:
            if t.get("pagina") != rot.get("pagina"):
                continue
            dy = abs(t.get("y", 0) - rot.get("y", 0))
            if dy <= 40 and abs(t.get("x", 0) - rot.get("x", 0)) <= 900:
                registrar(t, "rotulo-vizinho", extra=str(rot.get("texto")))
            elif (40 < t.get("y", 0) - rot.get("y", 0) <= 70
                  and abs(t.get("x", 0) - rot.get("x", 0)) <= 500):
                registrar(t, "rotulo-abaixo", extra=str(rot.get("texto")))

    for t in ordenados:  # plano B: qualquer faixa longa do documento
        registrar(t, "token")

    ordem = {"rotulo": 0, "rotulo-blocos": 1, "rotulo-vizinho": 2,
             "rotulo-abaixo": 3, "token": 4}
    faixas.sort(key=lambda f: ordem.get(f["origem"], 9))
    return faixas


# ---------------------------------------------------------------------------
# Avaliacao de uma chave candidata (estrutura + confirmacao cruzada)
# ---------------------------------------------------------------------------

def montar_contexto(cnpjs=None, numero=None, serie=None, data_emissao=None,
                    uf_emitente=None) -> dict:
    """Normaliza o contexto do documento usado na confirmacao da chave."""
    lista = []
    for c in cnpjs or []:
        d = re.sub(r"\D", "", str(c))
        if len(d) == 14 and d not in lista:
            lista.append(d)
    numero_int = None
    if numero not in (None, ""):
        d = re.sub(r"\D", "", str(numero))
        if d:
            numero_int = int(d)
    serie_int = None
    if serie not in (None, ""):
        d = re.sub(r"\D", "", str(serie))
        if d:
            serie_int = int(d)
    aamm = None
    m = re.match(r"(\d{2})[/.](\d{2})[/.](\d{4})", str(data_emissao or ""))
    if m:
        aamm = f"{m.group(3)[2:]}{m.group(2)}"
    return {"cnpjs": lista, "numero": numero, "numero_int": numero_int,
            "serie": serie, "serie_int": serie_int, "aamm": aamm,
            "uf_emitente": uf_emitente}


def avaliar_chave(chave: str, ctx: dict) -> dict:
    """Confere uma chave contra a estrutura e contra o contexto do documento."""
    chave = re.sub(r"\D", "", str(chave or ""))
    ctx = ctx or {}
    res = {"chave": chave, "checks": {}, "score": 0, "valida": False,
           "motivos": [], "decomposicao": None, "reforco": 0}
    if len(chave) != 44:
        res["motivos"].append(f"nao tem 44 digitos ({len(chave)})")
        res["checks"] = {"44_digitos": False}
        return res
    dec = decompor_chave(chave)
    res["decomposicao"] = dec
    chec = {
        "44_digitos": True,
        "dv": validar_dv(chave),
        "uf": dec["uf"] is not None,
        "modelo": dec["modelo"] == MODELO_NFE,
        "cnpj": dec["cnpj"] in (ctx.get("cnpjs") or []),
        "numero": (ctx.get("numero_int") is not None
                   and dec["numero_int"] == ctx["numero_int"]),
        "serie": (ctx.get("serie_int") is not None
                  and int(dec["serie"]) == ctx["serie_int"]),
        "aamm": (ctx.get("aamm") is not None and dec["aamm"] == ctx["aamm"]),
    }
    if ctx.get("uf_emitente"):
        chec["uf_emitente"] = dec["uf"] == ctx["uf_emitente"]
    res["checks"] = chec
    res["score"] = (6 * chec["dv"] + 5 * chec["cnpj"] + 4 * chec["numero"]
                    + 2 * chec["serie"] + 2 * chec["aamm"] + 2 * chec["uf"]
                    + 2 * chec["modelo"]
                    + 3 * chec.get("uf_emitente", True))
    res["reforco"] = sum(1 for k in ("cnpj", "numero", "serie", "aamm")
                         if chec[k])

    if not chec["dv"]:
        res["motivos"].append("digito verificador invalido")
    if not chec["uf"]:
        res["motivos"].append(f"codigo de UF invalido ({dec['cuf']})")
    elif ctx.get("uf_emitente") and dec["uf"] != ctx["uf_emitente"]:
        res["motivos"].append(f"UF da chave ({dec['uf']}) difere do emitente "
                              f"({ctx['uf_emitente']})")
    if not chec["modelo"]:
        res["motivos"].append(f"modelo do documento != 55 ({dec['modelo']})")
    if not chec["cnpj"]:
        res["motivos"].append("CNPJ da chave nao foi encontrado no documento")
    if not chec["numero"]:
        res["motivos"].append("numero da NF nao confere com a chave")

    confirmacao = chec["cnpj"] or (chec["numero"] and chec["serie"])
    uf_confere = chec["uf"] and chec.get("uf_emitente", True)
    res["valida"] = bool(chec["dv"] and uf_confere and chec["modelo"]
                         and confirmacao)
    return res


def _candidatos_de_faixa(faixa: dict, ctx: dict) -> list:
    """Gera os candidatos de UMA faixa, com o metodo de obtencao.

    - 44+ digitos : todas as janelas de 44 digitos.
    - 43 digitos  : preserva a base lida. O DV e calculado apenas como
                    testemunha de auditoria; a chave exportada continua com
                    43 digitos e ``valida=False``.
    - menos de 43 : sem candidato (a faixa fica registrada como insuficiente).
    """
    digitos = faixa["digitos"]
    out = []
    nota_ocr = ("caracteres confundidos com digitos foram corrigidos "
                f"({faixa['bruto'][:12]}...)") if faixa["corrigiu_ocr"] else ""
    if len(digitos) >= 44:
        for i in range(len(digitos) - 43):
            janela = digitos[i:i + 44]
            av = avaliar_chave(janela, ctx)
            if av["score"] <= 0:
                continue
            av["metodo"] = ("leitura direta (44 digitos)"
                            if i == 0 else
                            f"janela deslocada +{i} na faixa do OCR")
            av["origem"] = faixa["origem"]
            av["evidencia"] = {"pagina": faixa["pagina"], "x": faixa["x"],
                               "y": faixa["y"], "bruto": faixa["bruto"]}
            if nota_ocr:
                av["nota_ocr"] = nota_ocr
            out.append(av)
    elif len(digitos) == 43:
        base = digitos
        dv = dv_mod11(base)
        if dv is None:
            return out
        chave = base + dv
        av = avaliar_chave(chave, ctx)
        # O DV recalculado nao e incorporado ao valor principal. Ele fica
        # somente como evidencia deterministica para revisao; os 43 digitos
        # lidos do OCR sao sempre preservados, mesmo sem contexto adicional.
        av["chave_base_43"] = base
        av["chave_com_dv_recalculado"] = chave
        av["dv_estimado"] = dv
        av["valida"] = False
        av["motivos"] = list(av.get("motivos") or [])
        av["motivos"].append("43 digitos lidos; digito verificador ausente")
        av["metodo"] = ("43 digitos lidos (DV estimado apenas para auditoria)"
                        if av["reforco"] < 1 else
                        "43 digitos lidos (estrutura conferida; DV estimado "
                        "apenas para auditoria)")
        av["origem"] = faixa["origem"]
        av["evidencia"] = {"pagina": faixa["pagina"], "x": faixa["x"],
                           "y": faixa["y"], "bruto": faixa["bruto"]}
        if nota_ocr:
            av["nota_ocr"] = nota_ocr
        out.append(av)
    return out


def candidatos_chave(itens, ctx: dict) -> tuple:
    """Gera e ordena os candidatos de chave a partir dos itens do OCR.

    Devolve (candidatos, faixas). Cada candidato carrega checks, score,
    metodo e a evidencia (pagina/posicao/faixa original) para auditoria.
    """
    faixas = faixas_candidatas(itens)
    vistos = set()
    cands = []
    for faixa in faixas:
        for av in _candidatos_de_faixa(faixa, ctx):
            if av["chave"] in vistos:
                continue
            vistos.add(av["chave"])
            cands.append(av)
    cands.sort(key=lambda c: (c["valida"], c["score"], c["reforco"]),
               reverse=True)
    return cands, faixas


def escolher_chave(itens, ctx: dict) -> dict:
    """Escolhe a chave de acesso do documento com base em evidencias.

    Devolve::

        {"chave", "valida", "metodo", "motivos", "candidatos", "faixas",
         "alertas"}

    * ``valida=True``  somente quando ha DV valido E confirmacao cruzada com
      outros campos (rever :func:`avaliar_chave`).
    * Quando somente 43 digitos sao lidos, eles sao retornados no campo
      ``chave`` e ``valida=False``; o DV estimado fica separado na auditoria.
    * Sem qualquer candidato, ``chave=None``.
    """
    cands, faixas = candidatos_chave(itens, ctx)
    alertas = []
    if not cands:
        alertas.append("chave de acesso nao encontrada / ilegivel no OCR")
        return {"chave": None, "valida": False, "metodo": None,
                "motivos": ["nenhum candidato de 44 digitos"],
                "candidatos": [], "faixas": faixas, "alertas": alertas}

    melhor = cands[0]
    validos = [c for c in cands if c["valida"]]
    if validos:
        melhor = validos[0]
    else:
        # nao ha chave confirmada: mantem a melhor evidencia disponivel, mas
        # distingue o DV realmente lido do DV apenas estimado.
        comp_dv = [c for c in cands if c["checks"].get("dv")]
        if comp_dv:
            melhor = comp_dv[0]
            if melhor.get("chave_base_43"):
                alertas.append(
                    "chave com DV apenas estimado; os 43 digitos foram "
                    "preservados sem confirmacao - revisar manualmente")
            else:
                alertas.append(
                    "chave com DV valido, porem SEM confirmacao cruzada com "
                    "os demais campos da nota - revisar manualmente")
        else:
            alertas.append(
                "nenhuma sequencia de 44 digitos com DV valido foi lida")
    for m in melhor.get("motivos") or []:
        alertas.append(f"chave: {m}")
    metodo = melhor.get("metodo") or ""
    chave_retorno = melhor.get("chave_base_43") or melhor.get("chave")
    dv_estimado = melhor.get("dv_estimado")
    chave_reconstruida = melhor.get("chave_com_dv_recalculado")
    if melhor.get("chave_base_43"):
        alertas.append("chave parcial preservada com 43 digitos; DV ausente")
    if not melhor["valida"]:
        confianca = "baixa"
    elif metodo.startswith("leitura direta") and not melhor.get("nota_ocr"):
        confianca = "alta"
    else:
        confianca = "media"
    return {"chave": chave_retorno, "valida": bool(melhor["valida"]),
            "metodo": metodo,
            "confianca": confianca, "motivos": melhor.get("motivos"),
            "chave_dv_estimado": dv_estimado,
            "chave_reconstruida": chave_reconstruida,
            "candidatos": cands, "faixas": faixas, "alertas": alertas}



# ---------------------------------------------------------------------------
# Numero da NF
# ---------------------------------------------------------------------------

def validar_numero_da_nota(numero, chave: str, dec: dict = None) -> dict:
    """Confere o numero lido no rotulo 'N. da NF' com o numero da chave."""
    res = {"numero": numero, "numero_normalizado": None, "confere": None,
           "motivos": []}
    if numero in (None, ""):
        res["motivos"].append("numero da NF nao foi lido no DANFE")
        if dec:
            res["numero_normalizado"] = dec.get("numero_int")
        return res
    digitos = re.sub(r"\D", "", str(numero))
    if not digitos:
        res["motivos"].append(f"numero ilegivel: {numero!r}")
        return res
    res["numero_normalizado"] = int(digitos)
    if dec:
        res["confere"] = int(digitos) == dec.get("numero_int")
        if not res["confere"]:
            res["motivos"].append(
                f"numero do DANFE ({int(digitos)}) difere do numero embutido "
                f"na chave ({dec.get('numero_int')})")
    return res


# ---------------------------------------------------------------------------
# Consistencias de pesos, quantidades e valores
# ---------------------------------------------------------------------------

def _num(valor):
    """Converte para float aceitando int/float/str de valor ja normalizado."""
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    try:
        return float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        return None


def peso_estimado_kg(produtos) -> float | None:
    """Converte para kg a quantidade dos itens medidos em TON/T.

    Valor DERIVADO: usado apenas para conferencia; nunca substitui um peso
    fiscal ausente (ver ``validar_consistencia``).
    """
    total = 0.0
    achou = False
    for p in produtos or []:
        und = str((p or {}).get("unidade") or "").strip().upper()
        if und not in ("TON", "TONS", "T", "TN", "TO"):
            continue
        q = _num((p or {}).get("quantidade"))
        if q is None:
            continue
        total += q * 1000.0
        achou = True
    return total if achou else None


def validar_consistencia(info: dict) -> dict:
    """Verificacoes cruzadas da nota e dos itens.

    Devolve ``{"alertas", "por_produto", "revisao_manual",
    "peso_estimado_kg"}``. Nao altera os valores fiscais: apenas sinaliza.
    """
    info = info or {}
    alertas = []
    por_produto = []
    produtos = info.get("produtos") or []

    # --- chave / numero ----------------------------------------------------
    dec = None
    chave = info.get("chave_de_acesso")
    if isinstance(chave, str) and len(re.sub(r"\D", "", chave)) == 44:
        dec = decompor_chave(chave)
    if not info.get("chave_valida"):
        alertas.append("chave de acesso nao validada (revisar manualmente)")
    num = validar_numero_da_nota(info.get("numero_nota"), chave, dec)
    if num["motivos"]:
        for m in num["motivos"]:
            alertas.append(m)
    if dec and info.get("data_emissao"):
        ctx = montar_contexto(data_emissao=info.get("data_emissao"))
        if ctx.get("aamm") and ctx["aamm"] != dec["aamm"]:
            alertas.append(
                f"data de emissao ({info.get('data_emissao')}) incompativel "
                f"com o ano/mes da chave ({dec['aamm']})")

    # --- pesos -------------------------------------------------------------
    pb = _num(info.get("peso_bruto"))
    pl = _num(info.get("peso_liquido"))
    if pb is None and pl is None:
        alertas.append("pesos bruto e liquido ausentes")
    else:
        if pb is not None and pl is not None and pb == 0 and pl > 0:
            alertas.append(
                "peso bruto = 0 com peso liquido > 0 - inconsistencia do "
                "documento; verificar")
        if pb and pl and pb < pl:
            alertas.append("peso bruto menor que o peso liquido")
    est = peso_estimado_kg(produtos)
    if est is not None:
        if pl is None:
            alertas.append(
                f"peso liquido ausente; quantidade convertida indica "
                f"~{est:.3f} kg (VALOR DERIVADO - nao substitui o campo fiscal)")
        elif abs(est - pl) > max(1.0, 0.01 * pl):
            alertas.append(
                f"quantidade x 1000 ({est:.3f} kg) difere do peso liquido "
                f"({pl:.3f} kg)")
    vol = _num(info.get("volume_litros"))
    if vol and pl:
        alertas.append("nota com volume (litros) e peso liquido - conferir "
                       "unidades")

    # --- itens -------------------------------------------------------------
    if not produtos:
        alertas.append("nenhum produto identificado na nota")
    soma_total = 0.0
    tem_total = False
    vistos = {}
    for i, p in enumerate(produtos, 1):
        pa = []
        if not isinstance(p, dict):
            pa.append("item invalido")
        else:
            desc = (p.get("descricao_original") or p.get("descricao") or "")
            if not str(desc).strip():
                pa.append("item sem descricao")
            if p.get("confianca_classificacao") == "baixa":
                pa.append("classificacao com baixa confianca")
            if not p.get("unidade"):
                pa.append("unidade comercial ausente")
            q = _num(p.get("quantidade"))
            u = _num(p.get("valor_unitario"))
            t = _num(p.get("valor_total"))
            if q is not None and u is not None and t is not None:
                esperado = q * u
                if abs(esperado - t) > max(0.05, 0.005 * max(t, 1.0)):
                    pa.append(
                        f"quantidade x valor unitario ({esperado:.4f}) difere "
                        f"do total do item ({t:.4f})")
            if t is not None and not pa:
                soma_total += t
                tem_total = True
            chave_item = (str(p.get("codigo") or ""), str(desc).lower(),
                          q, t)
            if chave_item in vistos:
                pa.append(f"item duplicado (igual ao item {vistos[chave_item]})")
            else:
                vistos[chave_item] = i
        if pa:
            por_produto.append({"item": i, "alertas": pa})
            for a in pa:
                alertas.append(f"item {i}: {a}")

    total_doc = _num(info.get("valor_total_dos_produtos")) or _num(
        info.get("valor_da_nota"))
    if tem_total and total_doc is not None and len(produtos) > 1:
        if abs(soma_total - total_doc) > max(0.05, 0.005 * total_doc):
            alertas.append(
                f"soma dos itens ({soma_total:.2f}) difere do total da nota "
                f"({total_doc:.2f})")

    return {"alertas": alertas, "por_produto": por_produto,
            "revisao_manual": bool(alertas), "peso_estimado_kg": est}


# ---------------------------------------------------------------------------
# Autoteste
# ---------------------------------------------------------------------------

def _item(texto, x=100.0, y=100.0, pagina=1):
    return {"texto": texto, "x": x, "y": y, "pagina": pagina, "conf": 1.0}


if __name__ == "__main__":  # pragma: no cover
    FALHAS = []

    def checar(nome, obtido, esperado):
        ok = obtido == esperado
        if not ok:
            FALHAS.append(nome)
        print(f"   {'OK ' if ok else 'XX '} {nome}: {obtido!r}"
              f"{'' if ok else f' (esperado {esperado!r})'}")

    CHAVE_8643 = "51220723704333000601550010000086431283821809"
    BOGUS_8647 = "21220723704333000601550010000086471969573618"
    BASE43_8647 = "5122072370433300060155001000008647196957361"
    BASE42_8649 = "512207237043330006015500100000864910768224"

    ctx = montar_contexto(cnpjs=["23.704.333/0006-01"], numero="008643",
                          serie="1", data_emissao="15/07/2022",
                          uf_emitente="MT")
    av = avaliar_chave(CHAVE_8643, ctx)
    checar("chave 8643: valida e confirmada", av["valida"], True)
    checar("chave 8643: DV", av["checks"]["dv"], True)
    checar("chave 8643: UF", av["decomposicao"]["uf"], "MT")
    checar("chave 8643: numero", av["checks"]["numero"], True)

    ctx7 = montar_contexto(cnpjs=["23.704.333/0006-01"], numero="008647",
                           serie="1", data_emissao="18/07/2022",
                           uf_emitente="MT")
    checar("chave remendada 8647: DV isolado e valido",
           validar_dv(BOGUS_8647), True)
    av_bogus = avaliar_chave(BOGUS_8647, ctx7)
    checar("chave remendada 8647: REJEITADA (UF 21 = MA != MT)",
           av_bogus["valida"], False)

    itens43 = [_item("CHAVEDEACESSO"),
               _item(BASE43_8647, x=2035.0, y=545.0)]
    res43 = escolher_chave(itens43, ctx7)
    checar("chave 8647 (43 digitos): base preservada",
           res43["chave"], BASE43_8647)
    checar("chave 8647 (43 digitos): DV separado",
           res43["chave_dv_estimado"], dv_mod11(BASE43_8647))
    checar("chave 8647 (43 digitos): nao validada sem DV", res43["valida"], False)
    checar("chave 8647 (43 digitos): metodo",
           "DV estimado" in (res43["metodo"] or ""), True)

    itens42 = [_item("CHAVEDEACESSO"),
               _item(BASE42_8649, x=2055.0, y=266.0)]
    res42 = escolher_chave(itens42, montar_contexto(
        cnpjs=["23.704.333/0006-01"], numero="8649", serie="1",
        data_emissao="18/07/2022", uf_emitente="MT"))
    checar("chave 8649 (42 digitos): NAO inventada", res42["chave"], None)
    checar("chave 8649: sinalizada para revisao",
           any("nao encontrada" in a for a in res42["alertas"]), True)

    itens8662 = [_item("CHAVEDEACESSO 5'220723704333000601550010000086621"
                       "362784278", x=1933.0, y=203.0)]
    res66 = escolher_chave(itens8662, montar_contexto(
        cnpjs=["23.704.333/0006-01"], numero="8662", serie="1",
        data_emissao="20/07/2022", uf_emitente="MT"))
    checar("chave 8662 (apostrofo->1): recuperada",
           res66["chave"],
           "51220723704333000601550010000086621362784278")
    checar("chave 8662: valida", res66["valida"], True)

    # numero com zeros a esquerda preservado + normalizado para comparacao
    num = validar_numero_da_nota("008643", CHAVE_8643,
                                 decompor_chave(CHAVE_8643))
    checar("numero 008643 preservado", num["numero"], "008643")
    checar("numero 008643 normalizado", num["numero_normalizado"], 8643)
    checar("numero 008643 confere com a chave", num["confere"], True)

    # consistencia: peso bruto 0 + liquido 37000 + 37 TON -> alerta coerente
    info = {"chave_de_acesso": CHAVE_8643, "chave_valida": True,
            "numero_nota": "008643", "data_emissao": "15/07/2022",
            "peso_bruto": 0.0, "peso_liquido": 37000.0,
            "valor_da_nota": 215380.4,
            "produtos": [{"codigo": "P015", "unidade": "TON",
                          "quantidade": 37.0, "valor_unitario": 5821.0919,
                          "valor_total": 215380.4,
                          "descricao_original": "Fosfato Monoamonico",
                          "confianca_classificacao": "alta"}]}
    cons = validar_consistencia(info)
    checar("consistencia: peso estimado", cons["peso_estimado_kg"], 37000.0)
    checar("consistencia: alerta de peso bruto 0",
           any("peso bruto = 0" in a for a in cons["alertas"]), True)

    print("-" * 60)
    if FALHAS:
        print(f" FALHAS: {len(FALHAS)} -> {FALHAS}")
        raise SystemExit(1)
    print(" TODOS OS TESTES PASSARAM")
    raise SystemExit(0)

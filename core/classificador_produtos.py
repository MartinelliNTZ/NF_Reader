# -*- coding: utf-8 -*-
"""Classificacao semantica e padronizacao de insumos agricolas.

Recebe a DESCRICAO reconstruida a partir do OCR (texto imperfeito, com
palavras coladas, formulas quebradas, letras confundidas com digitos) e
devolve:

    - ``descricao_original``        : descricao com espacamento /
      capitalizacao / formulas quimicas normalizadas, SEM inventar conteudo.
    - ``nome_produto_normalizado``  : nome comercial/tecnico padronizado,
      preenchido SOMENTE quando houver evidencia suficiente.
    - ``categoria`` / ``subcategoria`` / ``formulacao``.
    - ``confianca_classificacao``   : "alta" | "media" | "baixa".
    - ``evidencias``                : sinais usados na decisao (auditoria).
    - ``revisao_manual``            : True quando a identificacao e incerta.

Regras de projeto
-----------------
* O NCM NAO nomeia produto: entra apenas como evidencia complementar de baixo
  peso (``classificar(..., ncm=...)``), nunca como unico criterio.
* Nada e inventado: concentracoes, marcas e formulacoes so aparecem quando
  existem no texto. Se nao houver evidencia, ``nome_produto_normalizado``
  fica ``None`` e ``revisao_manual`` fica ``True``.
* A estrutura de regras e extensivel: basta acrescentar um dict em ``REGRAS``
  ou um termo em ``LEXICO_ORTOGRAFICO``.

Uso:
    from core.classificador_produtos import classificar
    dados = classificar("FosfatoMonoamonico11%N-52%P205- Granulado")
"""

from __future__ import annotations

import re
import unicodedata


# ---------------------------------------------------------------------------
# Normalizacao basica
# ---------------------------------------------------------------------------

def _sem_acentos(texto: str) -> str:
    s = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in s if not unicodedata.combining(c))


def norm(texto) -> str:
    """Minusculas, sem acento, espacos colapsados."""
    if texto is None:
        return ""
    t = _sem_acentos(str(texto)).lower()
    return re.sub(r"\s+", " ", t).strip()


def compacto(texto) -> str:
    """Somente letras/digitos, minusculo, sem acento (chave de comparacao)."""
    return "".join(c for c in norm(texto) if c.isalnum())


# ---------------------------------------------------------------------------
# Estrutura de categorias (extensivel)
# ---------------------------------------------------------------------------

CATEGORIAS = {
    "FERT_MINERAL": {
        "nome": "Fertilizante mineral",
        "subcategorias": ["Nitrogenado", "Fosfatado", "Potassico",
                          "Formulado", "Simples", "Com micronutrientes"],
    },
    "FERT_ORGANICO": {
        "nome": "Fertilizante org\u00e2nico",
        "subcategorias": ["Simples", "Composto", "H\u00famus", "Esterco"],
    },
    "FERT_ORGANOMINERAL": {
        "nome": "Fertilizante organomineral",
        "subcategorias": ["Granulado", "Peletes", "Formulado"],
    },
    "CORRETIVO": {
        "nome": "Corretivo de solo",
        "subcategorias": ["Dolom\u00edtico", "Calc\u00edtico", "Magnesiano"],
    },
    "CONDICIONADOR": {
        "nome": "Condicionador de solo",
        "subcategorias": ["Gesso agr\u00edcola", "Pol\u00edmero", "Biochar"],
    },
    "SEMENTE": {
        "nome": "Semente",
        "subcategorias": ["Soja", "Milho", "Algod\u00e3o", "Feij\u00e3o",
                          "Pastagem", "Cereal", "Forrageira", "Outros"],
    },
    "PROPAGACAO": {
        "nome": "Material de propaga\u00e7\u00e3o",
        "subcategorias": ["Muda", "Estaca", "Semente bot\u00e2nica"],
    },
    "DEFENSIVO": {
        "nome": "Defensivo agr\u00edcola",
        "subcategorias": ["Herbicida", "Fungicida", "Inseticida", "Acaricida",
                          "Nematicida", "Bactericida", "Adjuvante",
                          "Regulador de crescimento"],
    },
    "BIOLOGICO": {
        "nome": "Produto biol\u00f3gico",
        "subcategorias": ["Inoculante", "Bioinseticida", "Biofungicida",
                          "Biofertilizante", "Bioestimulante"],
    },
    "COMBUSTIVEL": {
        "nome": "Combust\u00edvel",
        "subcategorias": ["Diesel", "Gasolina", "Etanol", "ARLA 32",
                          "Biodiesel", "Querosene"],
    },
    "LUBRIFICANTE": {
        "nome": "Lubrificante",
        "subcategorias": ["\u00d3leo lubrificante", "Graxa",
                          "Fluido hidr\u00e1ulico"],
    },
    "OUTRO": {
        "nome": "Outro insumo agr\u00edcola",
        "subcategorias": ["Embalagem", "Ferramenta", "Servi\u00e7o"],
    },
    "NAO_CLASSIFICADO": {"nome": "N\u00e3o classificado", "subcategorias": []},
}




# ---------------------------------------------------------------------------
# Lexico ortografico (restauracao de grafia/acentos de termos de insumo)
# ---------------------------------------------------------------------------
# Nao e uma tabela de produtos: e um dicionario de PALAVRAS usado apenas para
# reescrever a descricao do OCR com a grafia correta. Palavras desconhecidas
# sao preservadas exatamente como vieram do OCR. A chave e sempre o compacto
# (minusculo, sem acento) da palavra.

LEXICO_ORTOGRAFICO = {
    # --- fertilizantes ---
    "fosfato": "Fosfato", "monoamonico": "Monoam\u00f4nico",
    "monoamonio": "Monoam\u00f4nio", "diamonico": "Diam\u00f4nico",
    "fosfatado": "Fosfatado", "superfosfato": "Superfosfato",
    "simples": "Simples", "triplo": "Triplo", "termofosfato": "Termofosfato",
    "multifosfato": "Multifosfato", "cloreto": "Cloreto",
    "potassio": "Pot\u00e1ssio", "potacio": "Pot\u00e1ssio",
    "sulfato": "Sulfato", "amonio": "Am\u00f4nio", "nitrato": "Nitrato",
    "ureia": "Ureia", "calcario": "Calc\u00e1rio", "calcareo": "Calcareo",
    "dolomitico": "Dolom\u00edtico", "calcitico": "Calc\u00edtico",
    "magnesiano": "Magnesiano", "magnesio": "Magn\u00e9sio",
    "agricola": "Agr\u00edcola", "granulado": "Granulado",
    "granulada": "Granulado", "peletizado": "Peletizado",
    "micronutrientes": "Micronutrientes", "manganes": "Mangan\u00eas",
    "zinco": "Zinco", "cobre": "Cobre", "boro": "Boro",
    "molibdenio": "Molibd\u00eanio", "organomineral": "Organomineral",
    "organico": "Org\u00e2nico", "organica": "Org\u00e2nica",
    "mineral": "Mineral", "adubo": "Adubo", "fertilizante": "Fertilizante",
    "formulado": "Formulado", "gesso": "Gesso",
    "condicionador": "Condicionador", "corretivo": "Corretivo",
    "humus": "H\u00famus", "esterco": "Esterco", "composto": "Composto",
    "torta": "Torta", "cama": "Cama", "casca": "Casca",
    "solucao": "Solu\u00e7\u00e3o", "suspensao": "Suspens\u00e3o",
    "liquido": "L\u00edquido", "nitrogenado": "Nitrogenado",
    "potassico": "Pot\u00e1ssico", "solubilidade": "Solubilidade",
    # --- sementes / propagacao ---
    "semente": "Semente", "sementes": "Sementes", "muda": "Muda",
    "mudas": "Mudas", "cultivar": "Cultivar", "hibrido": "H\u00edbrido",
    "soja": "Soja", "milho": "Milho", "algodao": "Algod\u00e3o",
    "feijao": "Feij\u00e3o", "pastagem": "Pastagem",
    "braquiaria": "Braqui\u00e1ria", "brachiaria": "Brachiaria",
    "forrageira": "Forrageira", "sorgo": "Sorgo", "trigo": "Trigo",
    "girassol": "Girassol", "panico": "Panicum",
    # --- defensivos ---
    "herbicida": "Herbicida", "fungicida": "Fungicida",
    "inseticida": "Inseticida", "acaricida": "Acaricida",
    "nematicida": "Nematicida", "bactericida": "Bactericida",
    "adjuvante": "Adjuvante", "espalhante": "Espalhante",
    "glifosato": "Glifosato", "atrazina": "Atrazina", "paraquat": "Paraquat",
    "mancozeb": "Mancozeb", "propiconazol": "Propiconazol",
    "tebuconazol": "Tebuconazol", "azoxistrobina": "Azoxistrobina",
    "imidacloprido": "Imidacloprido", "tiametoxam": "Tiametoxam",
    "clorpirifos": "Clorpirif\u00f3s", "abamectina": "Abamectina",
    "deltametrina": "Deltametrina", "oxicloreto": "Oxicloreto",
    # --- biologicos ---
    "inoculante": "Inoculante", "biologico": "Biol\u00f3gico",
    "bradyrhizobium": "Bradyrhizobium", "azospirillum": "Azospirillum",
    "bacillus": "Bacillus", "trichoderma": "Trichoderma",
    "rizobio": "Riz\u00f3bio", "rhizobium": "Rhizobium",
    "bioestimulante": "Bioestimulante", "biofertilizante": "Biofertilizante",
    # --- combustiveis / lubrificantes ---
    "diesel": "Diesel", "gasolina": "Gasolina", "etanol": "Etanol",
    "alcool": "\u00c1lcool", "arla": "ARLA", "lubrificante": "Lubrificante",
    "graxa": "Graxa", "hidraulico": "Hidr\u00e1ulico", "oleo": "\u00d3leo",
    # --- termos fiscais que o OCR costuma colar na descricao ---
    "obs": "Obs", "lote": "Lote", "aplicacao": "Aplica\u00e7\u00e3o",
    "solo": "Solo", "via": "Via", "registro": "Registro", "mapa": "MAPA",
}


def _lexico_por_palavra(texto: str) -> str:
    """Reescreve as palavras conhecidas do lexico (preserva as demais)."""

    def troca(m):
        palavra = m.group(0)
        return LEXICO_ORTOGRAFICO.get(compacto(palavra), palavra)

    return re.sub(r"[A-Za-z\u00c0-\u00da][A-Za-z\u00c0-\u00fa./]*", troca, texto)

def _cat(chave: str) -> str:
    return CATEGORIAS[chave]["nome"]


# ---------------------------------------------------------------------------
# Correcao de notacao quimica (o OCR confunde 'O' com '0')
# ---------------------------------------------------------------------------
# Apenas NOTACAO: nenhuma concentracao/número e alterado.

_FORMULAS_OCR = (
    (re.compile(r"\bP\s*2\s*0\s*5\b"), "P2O5"),
    (re.compile(r"\bP\s*2\s*O\s*S\b"), "P2O5"),
    (re.compile(r"\bP\s*2\s*O\s*5\b"), "P2O5"),
    (re.compile(r"\bP2\s*OS\b"), "P2O5"),
    (re.compile(r"\bK\s*2\s*0\b"), "K2O"),
    (re.compile(r"\bK\s*2\s*O\b"), "K2O"),
    (re.compile(r"\bS\s*0\s*4\b"), "SO4"),
    (re.compile(r"\bC\s*a\s*0\b"), "CaO"),
    (re.compile(r"\bM\s*g\s*0\b"), "MgO"),
)


def corrigir_formulas(texto) -> str:
    """Normaliza a notacao quimica do OCR (P205 -> P2O5, K20 -> K2O)."""
    t = str(texto if texto is not None else "")
    for rx, destino in _FORMULAS_OCR:
        t = rx.sub(destino, t)
    return t


# ---------------------------------------------------------------------------
# Reconstrucao da descricao
# ---------------------------------------------------------------------------

_RE_CAMEL = re.compile(r"(?<=[a-z\u00e0-\u00fa])(?=[A-Z\u00c0-\u00da])")
# "Monoamonico11%" -> "Monoamonico 11%"
_RE_LETRA_CONC = re.compile(r"(?<=[a-z\u00e0-\u00fa])(?=\d{1,3}(?:[.,]\d+)?\s*%)")
# "11%N" -> "11% N" / "52%P2O5" -> "52% P2O5"
_RE_PCT_ELEM = re.compile(r"(\d)\s*%(?=[A-Za-z])")
# hifen como separador ("- 52%") - exceto na notacao NPK
_RE_HIFEN = re.compile(r"\s*[-\u2013\u2014]\s*")
_RE_TRIPLA = re.compile(r"(\d{1,3})\s*-\s*(\d{1,3})\s*-\s*(\d{1,3})")
# micronutriente colado: "0,5ZN" -> "0,5% Zn"
_RE_MICRO = re.compile(r"(\d(?:[.,]\d+)?)\s*(ZN|MN|CU|FE|MO|B)\b")
_RE_C_BARRA = re.compile(r"\bC\s*/\s*")
# conectivos que ficam minusculos ("CLORETO DE POTASSIO" -> "Cloreto de...")
_CONECTIVOS = {"de", "da", "do", "das", "dos", "com", "e", "em", "para",
               "por", "no", "na"}
# siglas que NUNCA devem ser "title-cased"
_SIGLAS = {"MAP", "DAP", "SSP", "SFT", "KCL", "NPK", "MOP", "SOP", "SAM",
           "UAN", "ARLA", "TSI", "CFOP", "NCM", "MAPA", "IBGE", "CPF", "CNPJ"}
_RE_SO_LETRAS = re.compile(r"^[A-Za-z\u00c0-\u00da]+$")


def _normalizar_caixa(texto: str) -> str:
    """CAPS -> Capitalizado (preserva siglas, formulas e conectivos)."""
    def troca(m):
        palavra = m.group(0)
        if not _RE_SO_LETRAS.match(palavra) or not palavra.isupper():
            return palavra
        if len(palavra) >= 2 and palavra.upper() in _SIGLAS:
            return palavra.upper()
        baixo = _sem_acentos(palavra).lower()
        if baixo in _CONECTIVOS:
            return baixo
        if len(palavra) < 4:
            return palavra
        return palavra.capitalize()

    return re.sub(r"[A-Z\u00c0-\u00da]{2,}", troca, texto)


def reconstruir_descricao(texto) -> str | None:
    """Reconstroi a descricao do produto com MINIMA intervencao.

    Corrige apenas: espacos entre palavras/concentracoes coladas, notacao
    quimica, hifen de formula e grafia de palavras conhecidas. Nao acrescenta
    nem remove conteudo do documento.
    """
    if texto is None:
        return None
    t = re.sub(r"\s+", " ", str(texto)).strip()
    if not t:
        return None
    t = corrigir_formulas(t)
    t = _RE_CAMEL.sub(" ", t)
    t = _RE_LETRA_CONC.sub(" ", t)
    t = _RE_MICRO.sub(lambda m: f"{m.group(1)}% {m.group(2).capitalize()}", t)
    t = _RE_C_BARRA.sub("+ ", t)
    t = _RE_PCT_ELEM.sub(r"\1% ", t)
    t = _RE_HIFEN.sub(" - ", t)
    t = _RE_TRIPLA.sub(r"\1-\2-\3", t)
    t = re.sub(r"\s+", " ", t).strip(" -,;")
    t = _normalizar_caixa(t)
    t = _lexico_por_palavra(t)
    t = re.sub(r"\s+", " ", t).strip()
    return t or None


# ---------------------------------------------------------------------------
# Extracao de formulacao (somente o que esta escrito)
# ---------------------------------------------------------------------------

_RE_N_PCT = re.compile(r"(\d{1,3})\s*%\s*(?:DE\s*)?N\b")
_RE_N_ANTES = re.compile(r"\bN\s*[-:]\s*(\d{1,3})\s*%")
_RE_P_PCT = re.compile(r"(\d{1,3})\s*%\s*(?:DE\s*)?P2O5")
_RE_P_ANTES = re.compile(r"\bP2O5\s*[-:]\s*(\d{1,3})\s*%")
_RE_K_PCT = re.compile(r"(\d{1,3})\s*%\s*(?:DE\s*)?K2O")
_RE_K_ANTES = re.compile(r"\bK2O\s*[-:]\s*(\d{1,3})\s*%")
_RE_TRIPLA_NUM = re.compile(r"\b(\d{1,2})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})\b")
_RE_MICRO_PCT = re.compile(
    r"(\d{1,2}(?:[.,]\d+)?)\s*%\s*(ZN|MN|CU|FE|MO|B|MG|CA|S)\b")


def extrair_formulacao(texto) -> dict:
    """Devolve a formulacao evidenciada no texto (nada e deduzido)."""
    t = corrigir_formulas(re.sub(r"\s+", " ", str(texto or "")))
    # aceita tambem a notacao colada do OCR ("C/0,5ZN" -> "+ 0,5% Zn")
    t = _RE_C_BARRA.sub("+ ", t)
    t = _RE_MICRO.sub(lambda m: f"{m.group(1)}% {m.group(2).capitalize()}", t)
    up = t.upper()
    res = {"formulacao": None, "n": None, "p2o5": None, "k2o": None,
           "micronutrientes": [], "grau": None}

    for rx_pct, rx_antes, campo in ((_RE_N_PCT, _RE_N_ANTES, "n"),
                                    (_RE_P_PCT, _RE_P_ANTES, "p2o5"),
                                    (_RE_K_PCT, _RE_K_ANTES, "k2o")):
        m = rx_pct.search(up) or rx_antes.search(up)
        if m:
            res[campo] = int(m.group(1))

    m3 = _RE_TRIPLA_NUM.search(t)
    if m3 and all(int(g) <= 100 for g in m3.groups()):
        res["grau"] = (f"{int(m3.group(1)):02d}-{int(m3.group(2)):02d}-"
                       f"{int(m3.group(3)):02d}")

    for m in _RE_MICRO_PCT.finditer(up):
        res["micronutrientes"].append(
            f"{m.group(1).replace('.', ',')}% {m.group(2).capitalize()}")

    partes = []
    if res["grau"]:
        partes.append(res["grau"])
    else:
        if res["n"] is not None:
            partes.append(f"{res['n']}% N")
        if res["p2o5"] is not None:
            partes.append(f"{res['p2o5']}% P2O5")
        if res["k2o"] is not None:
            partes.append(f"{res['k2o']}% K2O")
    partes.extend(res["micronutrientes"])
    res["formulacao"] = " - ".join(partes) if partes else None
    return res


def grau_npk(formulacao: str) -> str | None:
    """Extrai 'aa-bb-cc' de uma formulacao (ou None)."""
    if not formulacao:
        return None
    m = re.match(r"\s*(\d{1,2})-(\d{1,2})-(\d{1,2})", formulacao)
    if not m:
        return None
    return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


# ---------------------------------------------------------------------------
# Regras de classificacao (extensivel, avaliadas nesta ordem)
# ---------------------------------------------------------------------------
# termos : fragmentos COMPACTOS (minusculo, sem acento/pontuacao) procurados
#          como substring da descricao compactada.
# exige  : se presente, a regra so casa quando algum destes fragmentos existir
#          (evita falso positivo de termo generico).
# peso   : forca da evidencia (3 = forte, 2 = medio).

REGRAS = [
    # ---------------- fertilizantes minerais ------------------------------
    {"id": "map", "cat": "FERT_MINERAL", "sub": "Fosfatado", "peso": 3,
     "nome": "Fosfato Monoam\u00f4nico (MAP)",
     "termos": ["fosfatomonoamonico", "fosfatomonoamonio"]},
    {"id": "dap", "cat": "FERT_MINERAL", "sub": "Fosfatado", "peso": 3,
     "nome": "Fosfato Diam\u00f4nico (DAP)",
     "termos": ["fosfatodiamonico", "diamonico"]},
    {"id": "ssp", "cat": "FERT_MINERAL", "sub": "Fosfatado", "peso": 3,
     "nome": "Superfosfato Simples (SSP)",
     "termos": ["superfosfatossimples", "superfosfatosimples"]},
    {"id": "sft", "cat": "FERT_MINERAL", "sub": "Fosfatado", "peso": 3,
     "nome": "Superfosfato Triplo (SFT)",
     "termos": ["superfosfatotriplo", "sft"]},
    {"id": "termofosfato", "cat": "FERT_MINERAL", "sub": "Fosfatado",
     "peso": 3, "nome": "Termofosfato", "termos": ["termofosfato"]},
    {"id": "multifosfato", "cat": "FERT_MINERAL", "sub": "Fosfatado",
     "peso": 3, "nome": "Multifosfato", "termos": ["multifosfato"]},
    {"id": "fosfato_natural", "cat": "FERT_MINERAL", "sub": "Fosfatado",
     "peso": 2, "nome": "Fosfato Natural",
     "termos": ["fosfatonatural", "fosfatoreativo"]},
    {"id": "kcl", "cat": "FERT_MINERAL", "sub": "Pot\u00e1ssico", "peso": 3,
     "nome": "Cloreto de Pot\u00e1ssio (KCl)",
     "termos": ["cloretodepotassio", "cloretodepotacio", "kcl"]},
    {"id": "sulfato_k", "cat": "FERT_MINERAL", "sub": "Pot\u00e1ssico",
     "peso": 3, "nome": "Sulfato de Pot\u00e1ssio (K2SO4)",
     "termos": ["sulfatodepotassio", "sulfatodepotacio"]},
    {"id": "ureia", "cat": "FERT_MINERAL", "sub": "Nitrogenado", "peso": 3,
     "nome": "Ureia", "termos": ["ureia", "urieia"]},
    {"id": "sulfato_am", "cat": "FERT_MINERAL", "sub": "Nitrogenado",
     "peso": 3, "nome": "Sulfato de Am\u00f4nio",
     "termos": ["sulfatodeamonio", "sulfatoamonio"]},
    {"id": "nitrato_am", "cat": "FERT_MINERAL", "sub": "Nitrogenado",
     "peso": 3, "nome": "Nitrato de Am\u00f4nio",
     "termos": ["nitratodeamonio"]},
    {"id": "nitrato_ca", "cat": "FERT_MINERAL", "sub": "Nitrogenado",
     "peso": 3, "nome": "Nitrato de C\u00e1lcio",
     "termos": ["nitratodecalcio", "nitrocalcio"]},
    # ---------------- calcario / gesso ------------------------------------
    {"id": "calcario_dolom", "cat": "CORRETIVO", "sub": "Dolom\u00edtico",
     "peso": 3, "nome": "Calc\u00e1rio Dolom\u00edtico",
     "termos": ["calcareodolomitico", "calcariodolomitico", "dolomitico"]},
    {"id": "calcario_calc", "cat": "CORRETIVO", "sub": "Calc\u00edtico",
     "peso": 3, "nome": "Calc\u00e1rio Calc\u00edtico",
     "termos": ["calcareocalcitico", "calcariocalcitico", "calcitico"]},
    {"id": "calcario", "cat": "CORRETIVO", "sub": "Dolom\u00edtico", "peso": 2,
     "nome": "Calc\u00e1rio Agr\u00edcola",
     "termos": ["calcareo", "calcario"]},
    {"id": "gesso", "cat": "CONDICIONADOR", "sub": "Gesso agr\u00edcola",
     "peso": 3, "nome": "Gesso Agr\u00edcola",
     "termos": ["gessoagricola", "sulfatodecalcio", "gesso"]},
    # ---------------- organicos / organominerais --------------------------
    {"id": "organomineral", "cat": "FERT_ORGANOMINERAL", "sub": "Granulado",
     "peso": 3, "nome": "Fertilizante Organomineral",
     "termos": ["organomineral"]},
    {"id": "organico", "cat": "FERT_ORGANICO", "sub": "Simples", "peso": 2,
     "nome": "Fertilizante Org\u00e2nico",
     "termos": ["fertilizanteorganico", "aduboorg", "esterco", "humus",
                "compostoorg", "turfa", "tortade"]},
    # ---------------- sementes / propagacao -------------------------------
    {"id": "semente_soja", "cat": "SEMENTE", "sub": "Soja", "peso": 3,
     "nome": "Semente de Soja", "exige": ["semente"],
     "termos": ["sementedesoja"]},
    {"id": "semente_milho", "cat": "SEMENTE", "sub": "Milho", "peso": 3,
     "nome": "Semente de Milho", "exige": ["semente"],
     "termos": ["sementedemilho"]},
    {"id": "semente_algodao", "cat": "SEMENTE", "sub": "Algod\u00e3o",
     "peso": 3, "nome": "Semente de Algod\u00e3o", "exige": ["semente"],
     "termos": ["sementedealgodao"]},
    {"id": "semente_feijao", "cat": "SEMENTE", "sub": "Feij\u00e3o", "peso": 3,
     "nome": "Semente de Feij\u00e3o", "exige": ["semente"],
     "termos": ["sementedefeijao"]},
    {"id": "semente_pasto", "cat": "SEMENTE", "sub": "Pastagem", "peso": 2,
     "nome": "Semente de Pastagem",
     "exige": ["semente", "braqui", "brachi", "pasto", "forrag", "panicum"],
     "termos": ["sementedepastagem", "braquiaria", "brachiaria",
                "forrageira", "panicum", "mombaca"]},
    {"id": "semente", "cat": "SEMENTE", "sub": "Outros", "peso": 2,
     "nome": None, "termos": ["semente", "cultivar", "hibrido"]},
    {"id": "muda", "cat": "PROPAGACAO", "sub": "Muda", "peso": 2,
     "nome": None, "termos": ["muda", "mudas", "estaca"]},
    # ---------------- defensivos ------------------------------------------
    {"id": "herbicida", "cat": "DEFENSIVO", "sub": "Herbicida", "peso": 3,
     "nome": None,
     "termos": ["herbicida", "glifosato", "atrazina", "paraquat", "dicamba",
                "imazaquim", "imazetapir", "clomazona", "flumioxazina",
                "sulfentrazona", "tembotriona", "nicosulfuron", "haloxifope",
                "2,4d", "24d", "diuron", "hexazinona", "metribuzim",
                "glufosinato", "clethodim", "fluazifope"]},
    {"id": "fungicida", "cat": "DEFENSIVO", "sub": "Fungicida", "peso": 3,
     "nome": None,
     "termos": ["fungicida", "mancozeb", "propiconazol", "tebuconazol",
                "azoxistrobina", "ciproconazol", "fluxapiroxade",
                "clorotalonil", "trifloxistrobina", "epoxiconazol",
                "difeconazol", "metalaxil", "oxicloretodecobre", "carbendazim",
                "triadimenol", "protioconazol"]},
    {"id": "inseticida", "cat": "DEFENSIVO", "sub": "Inseticida", "peso": 3,
     "nome": None,
     "termos": ["inseticida", "imidacloprido", "lambda", "cialotrina",
                "tiametoxam", "clorpirifos", "betaciflutrina", "deltametrina",
                "espinosade", "tiodicarbe", "metomil", "acefato", "abamectina",
                "bifentrina", "fipronil", "cipermetrina"]},
    {"id": "acaricida", "cat": "DEFENSIVO", "sub": "Acaricida", "peso": 3,
     "nome": None, "termos": ["acaricida", "propargito"]},
    {"id": "nematicida", "cat": "DEFENSIVO", "sub": "Nematicida", "peso": 3,
     "nome": None, "termos": ["nematicida", "aldicarbe"]},
    {"id": "adjuvante", "cat": "DEFENSIVO", "sub": "Adjuvante", "peso": 2,
     "nome": None,
     "termos": ["adjuvante", "espalhante", "surfactante", "oleomineral"]},
    # ---------------- biologicos ------------------------------------------
    {"id": "inoculante", "cat": "BIOLOGICO", "sub": "Inoculante", "peso": 3,
     "nome": "Inoculante",
     "termos": ["inoculante", "bradyrhizobium", "azospirillum", "rhizobium",
                "rizobio", "micorriza"]},
    {"id": "biologico", "cat": "BIOLOGICO", "sub": "Bioinseticida", "peso": 2,
     "nome": None,
     "termos": ["bacillussubtilis", "bacillusthuringiensis", "trichoderma",
                "metarhizium", "beauveria", "bioinseticida", "biofungicida",
                "biofertilizante", "bioestimulante"]},
    # ---------------- combustiveis / lubrificantes ------------------------
    {"id": "diesel", "cat": "COMBUSTIVEL", "sub": "Diesel", "peso": 3,
     "nome": None,
     "termos": ["oleodiesel", "diesels10", "diesels500", "diesel", "s10"]},
    {"id": "gasolina", "cat": "COMBUSTIVEL", "sub": "Gasolina", "peso": 3,
     "nome": None, "termos": ["gasolina"]},
    {"id": "etanol", "cat": "COMBUSTIVEL", "sub": "Etanol", "peso": 3,
     "nome": None, "termos": ["etanol", "alcool"]},
    {"id": "arla", "cat": "COMBUSTIVEL", "sub": "ARLA 32", "peso": 3,
     "nome": "ARLA 32", "termos": ["arla32", "arla"]},
    {"id": "lubrificante", "cat": "LUBRIFICANTE",
     "sub": "\u00d3leo lubrificante", "peso": 2, "nome": None,
     "termos": ["lubrificante", "oleohidraulico", "graxa", "oleomotor"]},
]

# NCM -> categoria. Evidencia COMPLEMENTAR: nunca define o nome do produto.
NCM_CATEGORIA = {
    "3102": "FERT_MINERAL", "3103": "FERT_MINERAL", "3104": "FERT_MINERAL",
    "3105": "FERT_MINERAL", "3101": "FERT_ORGANICO", "2510": "FERT_MINERAL",
    "2522": "CORRETIVO", "2523": "CONDICIONADOR", "1201": "SEMENTE",
    "1001": "SEMENTE", "1005": "SEMENTE", "1209": "SEMENTE",
    "3808": "DEFENSIVO", "2710": "COMBUSTIVEL", "2711": "COMBUSTIVEL",
    "2207": "COMBUSTIVEL", "3403": "LUBRIFICANTE",
}

# Termos que indicam CARACTERISTICA do produto (nunca produto independente).
TERMOS_CARACTERISTICA = ("granulado", "granulada", "peletizado", "peletes",
                         "farelado", "microgranulado", "liquido", "solucao",
                         "suspensao", "cristal", "prill", "perolizado",
                         "extrusado", "farelo", "po")


def _melhor_regra(texto_compacto: str):
    """Devolve (regra, evidencias) com maior pontuacao; None se nenhuma casa."""
    melhor = None
    for ordem, regra in enumerate(REGRAS):
        exige = regra.get("exige")
        if exige and not any(t in texto_compacto for t in exige):
            continue
        evid = [t for t in regra["termos"] if t and t in texto_compacto]
        if not evid:
            continue
        score = regra["peso"] * 100 + max(len(t) for t in evid)
        if melhor is None or score > melhor[0]:
            melhor = (score, ordem, regra, evid)
    if melhor is None:
        return None
    return melhor[2], melhor[3]


def _nome_npk(form: dict) -> str | None:
    """Nome do formulado a partir do grau evidenciado (nada e suposto)."""
    grau = form.get("grau") or grau_npk(form.get("formulacao") or "")
    if not grau:
        return None
    nome = f"NPK {grau}"
    micros = form.get("micronutrientes") or []
    if micros:
        nome += " + " + ", ".join(micros)
    return nome


def _nome_da_regra(regra: dict, texto_compacto: str, form: dict):
    """Nome padronizado da regra (completado por evidencia do proprio texto).

    Nada e inventado: os complementos (S10, S500, Aditivada, Hidratado) sao
    lidos do documento; na ausencia deles usa-se a forma generica.
    """
    base = regra.get("nome")
    if base:
        return base
    rid = regra.get("id")
    if rid == "diesel":
        if "s10" in texto_compacto:
            return "Diesel S10"
        if "s500" in texto_compacto:
            return "Diesel S500"
        return "\u00d3leo Diesel"
    if rid == "gasolina":
        return ("Gasolina Aditivada" if "aditivada" in texto_compacto
                else "Gasolina")
    if rid == "etanol":
        return ("Etanol Hidratado" if "hidratado" in texto_compacto
                else "Etanol")
    return _nome_npk(form)


def _cat_chave(nome_categoria: str):
    """Inverso de ``_cat``: nome -> chave da categoria."""
    for chave, dados in CATEGORIAS.items():
        if dados["nome"] == nome_categoria:
            return chave
    return None


def classificar(descricao, ncm=None, codigo=None, unidade=None) -> dict:
    """Classifica e padroniza um produto a partir da descricao do OCR.

    Nunca levanta excecao: entradas invalidas resultam em
    "Nao classificado" + ``revisao_manual=True``.
    """
    desc_norm = reconstruir_descricao(descricao)
    bruto = norm(desc_norm or descricao)
    texto_compacto = compacto(bruto)
    form = extrair_formulacao(bruto)

    resultado = {
        "descricao_original": desc_norm,
        "nome_produto_normalizado": None,
        "categoria": _cat("NAO_CLASSIFICADO"),
        "subcategoria": None,
        "formulacao": form["formulacao"],
        "confianca_classificacao": "baixa",
        "evidencias": [],
        "caracteristicas": [],
        "revisao_manual": True,
    }
    if not texto_compacto:
        resultado["evidencias"].append("descricao vazia")
        return resultado

    for termo in TERMOS_CARACTERISTICA:
        if termo in texto_compacto:
            resultado["caracteristicas"].append(termo)

    ncm_evid = None
    if ncm:
        digitos = re.sub(r"\D", "", str(ncm))
        if len(digitos) >= 4:
            ncm_evid = NCM_CATEGORIA.get(digitos[:4])

    achado = _melhor_regra(texto_compacto)
    if achado:
        regra, evid = achado
        resultado["categoria"] = _cat(regra["cat"])
        resultado["subcategoria"] = regra["sub"]
        resultado["nome_produto_normalizado"] = _nome_da_regra(
            regra, texto_compacto, form)
        resultado["evidencias"].extend(evid)
    elif form.get("grau"):
        resultado["categoria"] = _cat("FERT_MINERAL")
        resultado["subcategoria"] = "Formulado"
        resultado["nome_produto_normalizado"] = _nome_npk(form)
        resultado["evidencias"].append(f"grau NPK {form['grau']}")
    elif ncm_evid:
        resultado["categoria"] = _cat(ncm_evid)
        resultado["evidencias"].append(f"NCM {ncm} (evidencia fraca)")
        return resultado
    elif any(t in texto_compacto for t in ("fertilizante", "adubo", "insumo")):
        resultado["categoria"] = _cat("FERT_MINERAL")
        resultado["evidencias"].append("termo generico 'fertilizante'")
        return resultado
    else:
        resultado["evidencias"].append("nenhuma regra reconheceu a descricao")
        return resultado

    if ncm_evid and ncm_evid != _cat_chave(resultado["categoria"]):
        resultado["evidencias"].append(
            f"aviso: NCM {ncm} sugere categoria diferente")

    peso = regra["peso"] if achado else 3
    if peso >= 3:
        conf = "alta" if resultado["nome_produto_normalizado"] else "media"
    else:
        conf = "media" if resultado["nome_produto_normalizado"] else "baixa"
    if form["formulacao"] and peso >= 2 and conf == "media":
        conf = "alta"
    resultado["confianca_classificacao"] = conf
    resultado["revisao_manual"] = (
        resultado["nome_produto_normalizado"] is None or conf == "baixa")
    return resultado



if __name__ == "__main__":  # pragma: no cover - autoteste rapido
    CASOS = [
        ("FosfatoMonoamonico11%N-52%P205- Granulado",
         "Fosfato Monoam\u00f4nico 11% N - 52% P2O5 - Granulado",
         "Fosfato Monoam\u00f4nico (MAP)", "Fertilizante mineral",
         "Fosfatado"),
        ("FosfatoMonoamonico11%N-52%P2O5",
         "Fosfato Monoam\u00f4nico 11% N - 52% P2O5",
         "Fosfato Monoam\u00f4nico (MAP)", "Fertilizante mineral",
         "Fosfatado"),
        ("CLORETO DE POTASSIO", "Cloreto de Pot\u00e1ssio",
         "Cloreto de Pot\u00e1ssio (KCl)", "Fertilizante mineral",
         "Pot\u00e1ssico"),
        ("UREIA 46%", "Ureia 46%", "Ureia", "Fertilizante mineral",
         "Nitrogenado"),
        ("06-30-06 C/0,5ZN", "06-30-06 + 0,5% Zn",
         "NPK 06-30-06 + 0,5% Zn", "Fertilizante mineral", "Formulado"),
        ("CALCARIO DOLOMITICO", "Calc\u00e1rio Dolom\u00edtico",
         "Calc\u00e1rio Dolom\u00edtico", "Corretivo de solo",
         "Dolom\u00edtico"),
        ("GESSO AGRICOLA", "Gesso Agr\u00edcola", "Gesso Agr\u00edcola",
         "Condicionador de solo", "Gesso agr\u00edcola"),
        ("OLEO DIESEL S10", "\u00d3leo Diesel S10", "Diesel S10",
         "Combust\u00edvel", "Diesel"),
    ]
    falhas = 0
    for texto, desc_esp, nome_esp, cat_esp, sub_esp in CASOS:
        got = classificar(texto)
        ok = (got["descricao_original"] == desc_esp
              and got["nome_produto_normalizado"] == nome_esp
              and got["categoria"] == cat_esp
              and got["subcategoria"] == sub_esp)
        if not ok:
            falhas += 1
        print(f"   {'OK ' if ok else 'XX '} {texto!r:<42} -> "
              f"{got['descricao_original']!r} | "
              f"{got['nome_produto_normalizado']!r} | "
              f"{got['categoria']}/{got['subcategoria']}")
    print(f"   falhas: {falhas}")
    raise SystemExit(1 if falhas else 0)


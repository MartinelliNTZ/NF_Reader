# -*- coding: utf-8 -*-
"""Reconstrucao da tabela de produtos/servicos do DANFE.

Este modulo implementa as etapas de INTERPRETACAO ESPACIAL:

* **Etapa C - secoes**: localiza os blocos do documento (cabecalho/identificacao,
  emitente, destinatario, transporte/pesos, produtos, dados adicionais) a partir
  das ANCORAS de texto, nunca de coordenadas fixas de um emissor.
* **Etapa D - tabela**: agrupa os tokens em LINHAS fisicas (tolerancia derivada
  da altura do texto / do DPI, nao um numero magico em pixels), mapeia as
  COLUNAS por rotulo (com tolerancia a erros de OCR) e reconstroi cada item.
* **Etapa E - candidatos**: escolhe o valor de cada celula por proximidade e
  coerencia, preservando a evidencia (posicao) de onde veio.

Regras centrais de segmentacao (as que evitavam os erros observados):

1. Uma linha SEM codigo e SEM valor numerico nunca abre um novo produto - ela e
   continuacao da descricao do item anterior (caso "Granulado").
2. Os pedacos de texto de uma mesma celula sao ordenados por (y, x) - a ordem de
   leitura do OCR - e nao por x, o que preservava "Granulado" na frente do nome.
3. Linhas apenas numericas (bandas de impostos separadas pelo OCR) sao
   incorporadas ao item corrente; nunca criam item.
4. Um item so e criado quando existe DESCRICAO com conteudo textual. Sem isso
   ele e descartado e sinalizado (nunca se inventa produto).
"""

from __future__ import annotations

import difflib
import re
import statistics
import unicodedata

try:
    from .normalizar_numeros import normalizar_numero
except ImportError:  # execucao direta: python core/tabela_produtos.py
    from normalizar_numeros import normalizar_numero


def _sem_acentos(texto) -> str:
    s = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in s if not unicodedata.combining(c))


def norm(texto) -> str:
    if texto is None:
        return ""
    return re.sub(r"\s+", " ", _sem_acentos(texto).lower()).strip()


def compacto(texto) -> str:
    return "".join(c for c in norm(texto) if c.isalnum())


# ---------------------------------------------------------------------------
# Etapa B - agrupamento de linhas (tolerancia relativa, nao absoluta)
# ---------------------------------------------------------------------------

def altura_mediana(itens, padrao=0.0) -> float:
    """Altura mediana dos tokens (0.0 quando o OCR nao trouxe o bounding box)."""
    alturas = []
    for e in itens or []:
        y0, y1 = e.get("y0"), e.get("y1")
        if y0 is None or y1 is None:
            continue
        h = float(y1) - float(y0)
        if h > 0:
            alturas.append(h)
    if not alturas:
        return padrao
    return float(statistics.median(alturas))


def tolerancia_linha(itens, dpi=300.0) -> float:
    """Tolerancia (em px) para considerar dois tokens da mesma linha.

    Usa a altura mediana do texto quando disponivel (independe da resolucao);
    caso contrario, cai para a proporcao do DPI de referencia (300).
    """
    med = altura_mediana(itens)
    if med > 0:
        return max(6.0, min(24.0, 0.85 * med))
    return 12.0 * (float(dpi or 300.0) / 300.0)


def agrupar_linhas(itens, tol=None, dpi=300.0) -> list:
    """Agrupa tokens em linhas fisicas (ordem de leitura)."""
    if not itens:
        return []
    if tol is None:
        tol = tolerancia_linha(itens, dpi)
    ordenados = sorted(itens, key=lambda t: (t.get("pagina", 1),
                                             t.get("y", 0.0), t.get("x", 0.0)))
    linhas = []
    atual = []
    for e in ordenados:
        if atual:
            ref = atual[-1]
            if (e.get("pagina", 1) != ref.get("pagina", 1)
                    or abs(e.get("y", 0.0) - ref.get("y", 0.0)) > tol):
                linhas.append(atual)
                atual = []
        atual.append(e)
    if atual:
        linhas.append(atual)
    return linhas


# ---------------------------------------------------------------------------
# Etapa C - reconhecimento das secoes do documento
# ---------------------------------------------------------------------------

SECOES = {
    "cabecalho": ("dadosdoproduto", "dadosdoprodutos", "dadosdosprodutos"),
    "produtos": ("dadosdoproduto", "dadosdoprodutos", "dadosdosprodutos",
                 "dadosdoprodutoservicos", "dadosdoprodutoservico",
                 "dadosdosprodutoservicos", "datosdoproduto",
                 "dadosdoprodutoservicios", "dadosdelproducto",
                 "dadosprodutoservico", "dadosprodutoservicos",
                 "dadosdosprodutosservicos", "didosdoproduto",
                 "dadosdoprodutoservco", "adosdosprodutoservicos",
                 "adosdosprodutosservicos", "transportadosdadosdoproduto",
                 "transportacosdadosdoproduto", "transportacosdacosdoproduto",
                 # deformacoes observadas nos JSON brutos da OS 039
                 "oadosdoprodutoiseryico", "oadosdoprodutoiservico",
                 "dadosdoprodutoiseryico", "dadosdoprodutoiservico"),
    "adicionais": ("dadosadicionais", "datosadicionales",
                   "informacoescomplementares", "valortotaldosservicos",
                   "valortotaldosservico", "valortotalposservicos",
                   "reservadoaofisco"),
    "destinatario": ("destinatarioremetente", "destinatario"),
    "transporte": ("transportadorvolumestransportados", "transportador"),
    "emitente": ("identificacaodoemitente", "emitente"),
    "identificacao": ("identificacaodanota", "natuzadaoperacao",
                      "naturezadaoperacao"),
}


def detectar_secoes(itens) -> dict:
    """Ancora cada secao do DANFE em um token (ou None quando ausente)."""
    secoes = {}
    for nome, rotulos in SECOES.items():
        achado = None
        for e in itens or []:
            ct = compacto(e.get("texto"))
            if not ct:
                continue
            if any(r in ct for r in rotulos):
                achado = e
                break
        secoes[nome] = achado
    return secoes


def regiao_produtos(itens) -> tuple:
    """Devolve (y_ini, y_fim, pagina) da tabela de produtos."""
    regioes = regioes_produtos(itens)
    return regioes[0] if regioes else (None, None, None)


def regioes_produtos(itens) -> list:
    """Localiza as tabelas de produtos página a página.

    DANFEs longos repetem o cabeçalho da tabela em cada página. A versão
    anterior guardava somente a primeira página e descartava os itens das
    continuações, especialmente no lote de 2025.
    """
    por_pagina = {}
    for e in itens or []:
        pagina = e.get("pagina", 1)
        por_pagina.setdefault(pagina, []).append(e)
    regioes = []
    for pagina in sorted(por_pagina):
        pagina_itens = sorted(por_pagina[pagina],
                              key=lambda t: (t.get("y", 0.0), t.get("x", 0.0)))
        inicios = [e for e in pagina_itens
                   if any(r in compacto(e.get("texto"))
                          for r in SECOES["produtos"])]
        if not inicios:
            # Plano B para OCR que perdeu completamente o titulo da secao:
            # uma linha com DESCRICAO + NCM/CFOP/UN/QTDE e uma âncora espacial
            # suficiente para localizar a tabela, sem depender de coordenada
            # fixa do documento.
            for linha in agrupar_linhas(pagina_itens):
                nomes = {classificar_rotulo_coluna(e.get("texto"))
                         for e in linha}
                nomes.discard(None)
                cabecalhos_dados = nomes & {"ncm", "cfop", "unidade",
                                             "quantidade", "valor_total",
                                             "valor_unitario", "codigo"}
                if (len(cabecalhos_dados) >= 3
                        and bool(nomes & {"ncm", "cfop"})):
                    ancora = min(linha, key=lambda e: e.get("x", 0.0))
                    inicios.append({"pagina": pagina,
                                    "y": min(e.get("y", 0.0)
                                              for e in linha),
                                    "x": ancora.get("x", 0.0),
                                    "texto": "cabecalho-produtos-inferido"})
                    break
        for indice, inicio in enumerate(inicios):
            ini = inicio.get("y", 0.0)
            fim = None
            for e in pagina_itens:
                if e.get("y", 0.0) <= ini:
                    continue
                ct = compacto(e.get("texto"))
                if any(r in ct for r in SECOES["adicionais"]):
                    fim = e.get("y", 0.0)
                    break
                if indice + 1 < len(inicios) and e is inicios[indice + 1]:
                    fim = e.get("y", 0.0)
                    break
            if fim is None:
                fim = max((e.get("y", 0.0) for e in pagina_itens),
                          default=ini)
            if fim > ini:
                regioes.append((ini, fim, pagina))
    return regioes


# ---------------------------------------------------------------------------
# Etapa D - mapeamento das colunas da tabela
# ---------------------------------------------------------------------------
# Cada campo recebe as VARIANTES textualmente conhecidas (inclusive as
# deformadas pelo OCR: VLRUNT/VLRLNIT/VLRUNTT, GCICMS, ALIOLO...). O casamento
# e feito sobre o texto COMPACTADO (minusculo, sem acento/pontuacao).

CAMPOS_NUMERICOS = ("quantidade", "valor_unitario", "valor_total", "desconto",
                    "bc_icms", "valor_icms", "valor_ipi", "aliquota", "vtrib")

LABELS_COLUNA = {
    "codigo": ("codigo", "codproduto", "codprod", "codigoproduto",
               "codigodoproduto", "codigoprodutoservico", "cod",
               "codigoproduto", "codigo produto"),
    "descricao": ("descricao", "descricaodoproduto", "descricaoproduto",
                  "descricaodosprodutos", "descricaodosprodutosservicos",
                  "descricaoprodutoservicos", "descricaodoservico",
                  "descricao do produto", "descr", "descric", "discrica",
                  "dosprodutos", "doproduto", "produto", "descricaodosservicos",
                  "descricaoservico"),
    "ncm": ("ncm", "ncmsh", "nomsi", "nm", "ncm sh", "ncm/sh"),
    "origem_cst": ("origemcst", "origcst", "orig", "cst", "origem",
                   "origem/cst", "orig-cst", "cstorigem", "origemdeicms",
                   "origecst"),
    "cfop": ("cfop",),
    "unidade": ("unid", "unidade", "und", "unds", "unti", "un",
                "unidadecomercial", "us", "unu"),
    "quantidade": ("qtde", "qtdb", "qtd", "qde", "quant", "quantidade", "qt",
                   "qtdes"),
    "valor_unitario": ("vlrunt", "vlrunit", "vlrlnit", "vlruntt",
                       "vlruntario", "vlrunitario", "valorunitario",
                       "vlr un", "vrunit", "unit", "vlunit", "vrlunt",
                       "valunit", "vlrunidade"),
    "desconto": ("desc", "desconto", "desu", "descont", "descon", "vlrdesc"),
    "valor_total": ("vlrtotal", "valortotal", "vlr total", "total", "valor",
                    "vlrtot", "vltotal"),
    "vtrib": ("vtrib", "vtribut", "valortributavel", "vtributavel"),
    "bc_icms": ("bcicms", "basedecalculodoicms", "basedecalculo", "bc icms",
                "basens", "bcicmsns", "basedeicms", "baseicms"),
    "valor_icms": ("vlricms", "valoricms", "vlr icms", "gcicms", "icms",
                   "vlricmsns", "vrlicms"),
    "valor_ipi": ("vlripi", "valoripi", "vlr ipi", "vlrtpi", "vlrpi", "ipi",
                  "vrlipi"),
    "aliquota": ("aliquot", "aliquota", "aliouota", "alicuota", "aliq",
                 "aliquotas", "aliolo", "aiiquota"),
}

# Ordem canonica das colunas da tabela de produtos do DANFE. Usada para
# recuperar colunas cujo ROTULO o OCR perdeu: o valor "escorrega" para a
# coluna vizinha e a ordem permite recoloca-lo no lugar certo.
ORDEM_COLUNAS = ("codigo", "descricao", "ncm", "origem_cst", "cfop", "unidade",
                 "quantidade", "valor_unitario", "valor_total", "desconto",
                 "vtrib", "bc_icms", "valor_icms", "valor_ipi", "aliquota")
_ORDEM_IDX = {nome: i for i, nome in enumerate(ORDEM_COLUNAS)}

# Indice invertido: variante compacta -> campo.
_VARIANTE_PARA_CAMPO = {}
for _campo, _variantes in LABELS_COLUNA.items():
    for _v in _variantes:
        _c = compacto(_v)
        if _c:
            _VARIANTE_PARA_CAMPO.setdefault(_c, _campo)
_VARIANTES_ORDENADAS = sorted(_VARIANTE_PARA_CAMPO.items(),
                              key=lambda kv: -len(kv[0]))

TAMANHO_MAX_ROTULO = 24

# A coluna mais larga do DANFE e a DESCRICAO. O cabecalho dela costuma ter de
# 25 a 35 letras ("DESCRICAO DOS PRODUTOS E SERVICOS") e o OCR ainda o deforma
# muito ("DSCRRCAODOSPREIOSSI..."), passando do corte TAMANHO_MAX_ROTULO. Sem
# reconhecer esse cabecalho a tabela ficava SEM coluna de descricao e nenhum
# item era criado (era a causa dos DANFEs de CALCARIO/KCL sairem com 0 itens).
# Por isso a descricao e reconhecida PELO PREFIXO, antes do corte por tamanho.
_PREFIXOS_DESCRICAO = ("descricao", "descricaodos", "descricaoproduto",
                       "descr", "dscr", "descri")


def classificar_rotulo_coluna(texto):
    """Deduz a qual coluna pertence um ROTULO de cabecalho (ou None).

    Aceita variacoes deformadas pelo OCR por semelhanca (>= 0.82). Rotulos com
    digitos ou longos demais sao recusados (nao sao cabecalho de coluna), com a
    EXCECAO do cabecalho da DESCRICAO (longo por natureza), reconhecido pelo
    prefixo. As variantes exatas sao testadas ANTES do prefixo para que
    "DESCONTO" (que comeca com "desc") continue sendo desconto.
    """
    ct = compacto(texto)
    if not ct or any(c.isdigit() for c in ct):
        return None
    if ct in _VARIANTE_PARA_CAMPO:
        return _VARIANTE_PARA_CAMPO[ct]
    if len(ct) >= 6 and any(ct.startswith(p) for p in _PREFIXOS_DESCRICAO):
        return "descricao"
    if len(ct) > TAMANHO_MAX_ROTULO:
        return None
    if len(ct) < 4:
        return None
    melhor = None
    for variante, campo in _VARIANTES_ORDENADAS:
        if abs(len(variante) - len(ct)) > 3:
            continue
        r = difflib.SequenceMatcher(None, ct, variante).ratio()
        if r >= 0.82 and (melhor is None or r > melhor[0]):
            melhor = (r, campo)
    return melhor[1] if melhor else None


def detectar_colunas(regiao) -> tuple:
    """Ancoras de coluna da tabela + ids dos tokens que sao rotulo.

    A primeira ocorrencia (em ordem de leitura) de cada rotulo define a ancora
    horizontal da coluna. Rotulos repetidos (ex.: o OCR imprime o cabecalho em
    duas bandas) nao criam ancoras duplicadas.
    """
    colunas = []
    marcados = set()
    vistos = set()
    ordenados = sorted(regiao, key=lambda t: (t.get("y", 0.0),
                                               t.get("x", 0.0)))

    def campo_valor_em_duas_linhas(e):
        """Resolve cabecalhos ``VALOR`` + ``UNIT/TOTAL/...`` empilhados."""
        if compacto(e.get("texto")) != "valor":
            return None
        alvos = {
            "unit": "valor_unitario", "unitario": "valor_unitario",
            "total": "valor_total", "desc": "desconto",
            "desconto": "desconto", "icms": "valor_icms",
            "ipi": "valor_ipi",
        }
        vizinhos = sorted(
            (o for o in ordenados if o is not e
             and abs(o.get("x", 0) - e.get("x", 0)) <= 42
             and abs(o.get("y", 0) - e.get("y", 0)) <= 42),
            key=lambda o: abs(o.get("y", 0) - e.get("y", 0)))
        for viz in vizinhos:
            alvo = alvos.get(compacto(viz.get("texto")))
            if alvo:
                return alvo
        return None

    for e in ordenados:
        nome = campo_valor_em_duas_linhas(e) or classificar_rotulo_coluna(
            e.get("texto"))
        if not nome:
            continue
        marcados.add(id(e))
        if nome in vistos:
            continue
        vistos.add(nome)
        colunas.append({"x": e.get("x", 0.0), "y": e.get("y", 0.0),
                        "nome": nome, "texto": e.get("texto")})
    return colunas, marcados


def distancia_maxima(colunas, largura=None) -> float:
    """Distancia maxima (px) entre token e ancora para atribuir a celula."""
    limite = 320.0
    if largura:
        limite = max(90.0, 0.13 * float(largura))
    if len(colunas) >= 3:
        xs = sorted(c["x"] for c in colunas)
        passos = [b - a for a, b in zip(xs, xs[1:]) if b - a > 1]
        if passos:
            limite = min(limite, max(90.0, 2.2 * statistics.median(passos)))
    return limite


def coluna_para(cx, colunas, limite):
    """Coluna mais proxima (por x) dentro do limite; None quando isolado."""
    melhor = None
    for c in colunas or []:
        d = abs(cx - c["x"])
        if melhor is None or d < melhor[0]:
            melhor = (d, c["nome"])
    if melhor is None or melhor[0] > limite:
        return None
    return melhor[1]


def _tem_digito(texto) -> bool:
    return any(c.isdigit() for c in str(texto or ""))


def _atribuir_por_proximidade(tokens, colunas, limite) -> dict:
    """Atribuicao simples (coluna mais proxima) - plano B do DP."""
    res = {}
    for tok in tokens:
        nome = coluna_para(tok.get("x", 0.0), colunas, limite)
        if nome is None:
            continue
        if nome in CAMPOS_NUMERICOS and not _tem_digito(tok.get("texto")):
            continue
        res.setdefault(nome, []).append((tok.get("y", 0.0), tok.get("x", 0.0),
                                         str(tok.get("texto") or "")))
    return res


def _expandir_celulas_numericas(tokens) -> list:
    """Divide celulas numericas coladas usando a largura do bounding box.

    Quando o OCR entrega ``quantidade / unitario / total`` como um unico
    token, a posicao proporcional de cada grupo dentro de ``x0..x1`` recupera
    as tres colunas sem depender do texto do emissor.
    """
    saida = []
    for tok in tokens or []:
        texto = str(tok.get("texto") or "")
        grupos = list(re.finditer(r"\d+(?:[.,]\d+)*", texto))
        x0, x1 = tok.get("x0"), tok.get("x1")
        largura_bbox = (float(x1) - float(x0)
                        if x0 is not None and x1 is not None else 0.0)
        somente_numerico = bool(
            re.fullmatch(r"[\d.,\s]+", texto.strip())
            or (largura_bbox >= 180.0 and " " in texto
                and re.fullmatch(r"[\d.,/\-\s]+", texto.strip())))
        if (len(grupos) < 2 or not somente_numerico or x0 is None
                or x1 is None or float(x1) <= float(x0)):
            saida.append(tok)
            continue
        largura = float(x1) - float(x0)
        for grupo in grupos:
            novo = dict(tok)
            centro = (grupo.start() + grupo.end()) / (2.0 * len(texto))
            novo["texto"] = grupo.group(0)
            novo["x"] = float(x0) + centro * largura
            novo["x0"] = novo["x"]
            novo["x1"] = novo["x"]
            saida.append(novo)
    return saida


def atribuir_colunas(tokens, colunas, limite) -> dict:
    """Atribui cada token a uma coluna respeitando a ORDEM canonica da tabela.

    Minimiza a soma das distancias horizontais sujeita a que as colunas
    escolhidas, lidas da esquerda para a direita, sigam a ordem canonica do
    DANFE (``ORDEM_COLUNAS``). Assim um valor cujo ROTULO o OCR perdeu volta
    para a coluna correta em vez de cair na vizinha.

    Devolve ``{nome_coluna: [(y, x, texto), ...]}``.
    """
    if not tokens or not colunas:
        return {}
    # A âncora do cabecalho DESCRICAO costuma ficar centralizada (x=604),
    # enquanto o texto começa bem à esquerda (x=382). Para texto alfabético,
    # a área entre CODIGO e NCM é mais confiável que a distância ao centro.
    desc_area = []
    demais = []
    c_desc = next((c for c in colunas if c["nome"] == "descricao"), None)
    c_codigo = next((c for c in colunas if c["nome"] == "codigo"), None)
    c_ncm = next((c for c in colunas if c["nome"] == "ncm"), None)
    for tok in tokens:
        texto = str(tok.get("texto") or "")
        x = tok.get("x", 0.0)
        eh_desc = (c_desc and c_ncm and c_codigo
                   and any(c.isalpha() for c in texto)
                   and not classificar_rotulo_coluna(texto)
                   and c_codigo["x"] + 50.0 <= x <= c_ncm["x"] - 20.0)
        (desc_area if eh_desc else demais).append(tok)
    tokens = demais
    tokens = _expandir_celulas_numericas(tokens)
    resultado_area = {}
    if desc_area:
        resultado_area["descricao"] = [
            (t.get("y", 0.0), t.get("x", 0.0), str(t.get("texto") or ""))
            for t in desc_area]
    if not tokens:
        return resultado_area
    # o DP percorre os tokens da ESQUERDA para a direita: a ordem canonica so
    # faz sentido por x (a ordem de leitura do OCR e por y e depois x)
    tokens = sorted(tokens, key=lambda t: (t.get("x", 0.0), t.get("y", 0.0)))
    cols = sorted(colunas, key=lambda c: _ORDEM_IDX.get(c["nome"], 99))
    n = len(cols)
    INF = float("inf")
    custo = []
    for tok in tokens:
        x = tok.get("x", 0.0)
        linha = []
        for c in cols:
            d = abs(x - c["x"])
            if d > limite:
                linha.append(INF)
            elif c["nome"] in CAMPOS_NUMERICOS and not _tem_digito(
                    tok.get("texto")):
                linha.append(INF)
            else:
                linha.append(d)
        custo.append(linha)
    if all(all(v == INF for v in linha) for linha in custo):
        return resultado_area
    acc = [linha[:] for linha in custo]
    ant = [[None] * n for _ in tokens]
    for i in range(1, len(tokens)):
        melhor_ate, melhor_k = INF, None
        for j in range(n):
            if acc[i - 1][j] < melhor_ate:
                melhor_ate = acc[i - 1][j]
                melhor_k = j
            if acc[i][j] < INF:
                acc[i][j] = acc[i][j] + melhor_ate if melhor_ate < INF else INF
                ant[i][j] = melhor_k
    j = min(range(n), key=lambda k: acc[-1][k])
    if acc[-1][j] == INF:
        res = _atribuir_por_proximidade(tokens, colunas, limite)
        for nome, valores in resultado_area.items():
            res.setdefault(nome, []).extend(valores)
        return res
    idx = [j]
    for i in range(len(tokens) - 1, 0, -1):
        j = ant[i][j]
        idx.append(j)
    idx.reverse()
    res = {}
    for tok, k in zip(tokens, idx):
        res.setdefault(cols[k]["nome"], []).append(
            (tok.get("y", 0.0), tok.get("x", 0.0), str(tok.get("texto") or "")))
    for nome, valores in resultado_area.items():
        res.setdefault(nome, []).extend(valores)
    return res


# ---------------------------------------------------------------------------
# Colunas inferidas a partir dos DADOS (quando o rotulo se perdeu no OCR)
# ---------------------------------------------------------------------------

def _predicado_coluna(nome):
    """Predicado de conteudo que identifica um valor da coluna 'nome'."""
    if nome == "unidade":
        return lambda t: t.strip().upper() in UNIDADES
    if nome == "codigo":
        return lambda t: bool(RX_CODIGO.match(t.strip()))
    if nome == "ncm":
        return lambda t: bool(RX_NCM.match(t.strip()))
    if nome == "cfop":
        return lambda t: bool(RX_CFOP.match(t.strip()))
    if nome == "origem_cst":
        return lambda t: bool(RX_ORIGEM.match(t.strip()))
    if nome == "quantidade":
        return lambda t: (bool(re.fullmatch(r"\d[\d.,]*", t.strip()))
                          and ("." in t or "," in t))
    if nome == "valor_unitario":
        return lambda t: bool(re.fullmatch(r"\d[\d.,]*", t.strip()))
    return None


def posicao_coerente(nome, x, colunas) -> bool:
    """O x respeita a vizinhanca canonica da coluna?"""
    idx = _ORDEM_IDX.get(nome, 99)
    anteriores = [c["x"] for c in colunas
                  if _ORDEM_IDX.get(c["nome"], 99) < idx]
    seguintes = [c["x"] for c in colunas
                 if _ORDEM_IDX.get(c["nome"], 99) > idx]
    if anteriores and x <= max(anteriores):
        return False
    if seguintes and x >= min(seguintes):
        return False
    return True


def inferir_colunas_por_dados(regiao, colunas) -> list:
    """Cria ancoras de coluna a partir dos DADOS quando o rotulo faltou.

    Ex.: em alguns DANFEs do lote o cabecalho nao traz 'QTDE'/'CFOP' legiveis;
    a coluna e entao reconstruida pela posicao do proprio valor, respeitando a
    ordem canonica e a vizinhanca das colunas ja conhecidas.
    """
    colunas = list(colunas)
    nomes = {c["nome"] for c in colunas}

    # DESCRICAO: quando o OCR destroi o cabecalho a ponto de nenhum prefixo
    # casar (ex.: 'DISCRKAOOSPR IOSSIRXCS'), a coluna e ancorada no TOKEN
    # ALFABETICO MAIS LONGO da PRIMEIRA linha da tabela - no DANFE o cabecalho
    # fica logo abaixo do titulo da secao e a descricao e, de longe, o texto
    # mais longo do bloco. Sem essa coluna NENHUM item e criado.
    if "descricao" not in nomes:
        linhas = [ln for ln in agrupar_linhas(regiao)
                  if not all(eh_rotulo_secao(e.get("texto")) for e in ln)]
        candidatos = linhas[0] if linhas else []
        escolhido = None
        for e in sorted(candidatos, key=lambda t: (t.get("y", 0.0),
                                                   t.get("x", 0.0))):
            txt = str(e.get("texto") or "").strip()
            ct = compacto(txt)
            if len(ct) < 10 or any(c.isdigit() for c in txt):
                continue
            if classificar_rotulo_coluna(txt) or eh_rotulo_secao(txt):
                continue
            if escolhido is None or len(ct) > len(escolhido[1]):
                escolhido = (e, ct)
        if escolhido is not None:
            colunas.append({"x": escolhido[0].get("x", 0.0),
                            "y": escolhido[0].get("y", 0.0),
                            "nome": "descricao", "texto": escolhido[0]["texto"],
                            "inferida": True,
                            "token_id": id(escolhido[0])})
            nomes.add("descricao")

    for nome in ("unidade", "codigo", "ncm", "cfop", "origem_cst",
                 "quantidade", "valor_unitario"):
        if nome in nomes:
            continue
        pred = _predicado_coluna(nome)
        if pred is None:
            continue
        for e in sorted(regiao, key=lambda t: (t.get("y", 0.0),
                                               t.get("x", 0.0))):
            txt = str(e.get("texto") or "").strip()
            if not txt or not pred(txt):
                continue
            if not posicao_coerente(nome, e.get("x", 0.0), colunas):
                continue
            colunas.append({"x": e.get("x", 0.0), "y": e.get("y", 0.0),
                            "nome": nome, "texto": txt, "inferida": True})
            nomes.add(nome)
            break
    return colunas


# ---------------------------------------------------------------------------
# Reconhecimento de observacoes/continuacao
# ---------------------------------------------------------------------------

# Marcadores de observacao tecnica reconhecidos no inicio de um texto (as
# alternativas da expressao abaixo documentam as variantes aceitas pelo OCR).
_RX_INICIO_OBS = re.compile(
    r"^\s*(?:obs|observa[cç][oõ]es?|lotes?|lotc|lolc|viasolo|via\s+solo|"
    r"reg\.?\s*mapa|registro\s*mapa|validade|aplica[cç][aã]o|armazen|"
    r"fabricacao|pedido|qtde)[:.\-;\s]?",
    re.IGNORECASE | re.UNICODE)

# Rotulos de SECAO que aparecem dentro da regiao de produtos e NAO sao itens.
ROTULOS_SECAO_TABELA = (
    "dadosdoproduto", "dadosdoprodutos", "dadosdosprodutos",
    "dadosdoprodutoservico", "dadosdoprodutoservicos",
    "dadosdosprodutoservicos", "datosdoproduto", "datosdoprodutos",
    "dadosdelproducto", "dadosdoprodutoservicios", "dadosdosprodutoservicios",
    "oadosdoprodutoiseryico", "oadosdoprodutoiservico",
    "dadosdoprodutoiseryico", "dadosdoprodutoiservico",
    "dadosprodutoservico", "dadosprodutoservicos", "dadosdosprodutosservicos",
    "didosdoproduto", "dadosdoprodutoservco", "adosdosprodutoservicos",
    "adosdosprodutosservicos", "transportadosdadosdoproduto",
    "transportacosdadosdoproduto", "transportacosdacosdoproduto",
    "valortotaldosservicos", "valortotaldosservico",
    "valortotalposservicos", "reservadoaofisco",
    "dadosadicionais", "datosadicionales", "informacoescomplementares",
    "reservadoaofisco", "chavedeacesso", "calculoimposto", "transportador",
)

RX_LOTE = re.compile(
    r"lo[tc][ce]?s?\s*\(?s?\)?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9./]{2,39})",
    re.I)
RX_REG_MAPA = re.compile(
    r"(?:reg\.?\s*mapa|registro\s*(?:no\s*)?mapa)\s*[:\-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 ./]{2,29})", re.I)


def eh_rotulo_secao(texto) -> bool:
    """True quando o texto e o titulo de uma SECAO (nao um item da tabela)."""
    ct = compacto(texto)
    if not ct:
        return False
    return any(ct.startswith(r) for r in ROTULOS_SECAO_TABELA)


def eh_observacao(texto) -> bool:
    """True quando o texto e observacao tecnica (lote, MAPA, aplicacao...).

    Marcadores testados no INICIO do texto, com separador exigido onde ha
    ambiguidade - assim 'REGULADOR DE CRESCIMENTO' (produto) nao e confundido
    com 'REG. MAPA' (observacao).
    """
    return bool(_RX_INICIO_OBS.match(str(texto or "")))


def texto_administrativo(texto) -> bool:
    """Identifica linhas de rodape/imposto que nao podem abrir produto."""
    ct = compacto(texto)
    return any(ct.startswith(prefixo) for prefixo in (
        "calculodo", "calculo", "digita", "visto", "inscricaomunicipal",
        "valor", "valortotal", "total", "issqn", "dadosadicionais",
        "transportador", "observ", "lote", "naturezadaoperacao",
        "formadepagamento", "reservadoaofisco"))


def separar_observacao(texto_desc):
    """Separa descricao comercial de observacao DENTRO da mesma celula.

    Quando o OCR cola a observacao na mesma linha/celula do item
    ('Fosfato... Granulado Obs:FERT.MINERALSIMPLES,APLICACAO'), a descricao
    termina na primeira palavra que e uma marca de observacao.

    Devolve ``(descricao, observacao)`` - observacao pode ser None.
    """
    palavras = [p for p in re.split(r"\s+", str(texto_desc or "").strip()) if p]
    for i, palavra in enumerate(palavras):
        if i == 0:
            continue
        if _RX_INICIO_OBS.match(palavra):
            return (" ".join(palavras[:i]).strip() or None,
                    " ".join(palavras[i:]).strip() or None)
    return (" ".join(palavras).strip() or None, None)


def extrair_obs_adicionais(prod: dict, texto: str) -> None:
    """Guarda lote / registro MAPA / observacoes do item (nunca na descricao)."""
    obs = prod.setdefault("observacoes", [])
    if texto and texto not in obs:
        obs.append(texto)
    if not prod.get("lote"):
        m = RX_LOTE.search(texto or "")
        if m:
            prod["lote"] = m.group(1).strip(" .;-")
    if not prod.get("registro_mapa"):
        m = RX_REG_MAPA.search(texto or "")
        if m:
            prod["registro_mapa"] = m.group(1).strip(" .;-")


def campo_por_area(token, colunas) -> str | None:
    """Coluna de um token que caiu FORA do limite de todas as ancoras.

    Um texto com letras entre a coluna de descricao e a de NCM pertence a
    descricao (a coluna de descricao e a mais larga do DANFE). Numeros fora de
    qualquer coluna sao ruido de outra secao e ficam de fora.
    """
    txt = str(token.get("texto") or "")
    if not any(c.isalpha() for c in txt):
        return None
    if classificar_rotulo_coluna(txt):
        return None
    x = token.get("x", 0.0)
    desc = ncm = None
    for c in colunas or []:
        if c["nome"] == "descricao":
            desc = c["x"]
        elif c["nome"] == "ncm":
            ncm = c["x"]
    if desc is None:
        return None
    if ncm is not None:
        if desc - 90.0 <= x <= ncm:
            return "descricao"
        return None
    return "descricao" if x <= desc + 500.0 else None


# ---------------------------------------------------------------------------
# Etapa E - escolha dos candidatos numericos
# ---------------------------------------------------------------------------

RX_TOKEN_NUM = re.compile(r"\d+(?:[.,]\d+)*")
RX_NCM = re.compile(r"^(?:\d{8}|\d{4}[./]\d{2}[./]\d{2})$")
RX_CFOP = re.compile(r"^[1-7]\d{3}$")
RX_ORIGEM = re.compile(r"^\d{1,3}/\d{1,2}$")
RX_CODIGO = re.compile(r"^[A-Za-z]{1,4}\d{2,8}$")

UNIDADES = {"TON", "TONS", "TN", "TO", "KG", "KGL", "KGS", "KGSC", "UN", "UND", "UNID",
            "UNI", "PC", "PCS", "L", "LT", "LTS", "LTR", "LITRO", "LITROS", "M",
            "M2", "M3", "SC", "CX", "GL", "BAG", "BIGBAG", "DZ", "FD", "BB",
            "DOSE", "HA", "ML", "T", "MIL", "G"}
UNIDADES_VOLUME = {"L", "LT", "LTS", "LTR", "LITRO", "LITROS"}

# mapa de confusoes tipicas de OCR em codigos alfanumericos (PO15 -> P015)
_OCR_DIG = str.maketrans({"O": "0", "o": "0", "I": "1", "i": "1", "l": "1",
                          "S": "5", "s": "5", "B": "8", "Z": "2", "G": "6"})


def corrigir_codigo(texto):
    """Corrige confusoes de OCR em codigos comerciais ('PO15' -> 'P015')."""
    if not isinstance(texto, str):
        return texto
    t = texto.strip()
    if RX_CODIGO.match(t):
        return t
    if not re.fullmatch(r"[A-Za-z0-9]{2,12}", t):
        return t
    cand = t.translate(_OCR_DIG)
    return cand if cand != t and RX_CODIGO.match(cand) else t


def normalizar_codigo(texto):
    """Normaliza o codigo comercial e devolve (codigo, codigo_original).

    O OCR troca digitos por letras parecidas: 'PO15'/'POIS' por 'P015'. A
    correcao so e aplicada quando HA EVIDENCIA de que aquelas letras eram
    digitos - isto e, quando a forma corrigida deixa o codigo com um prefixo
    alfabetico MENOR - e o texto lido e sempre preservado em
    ``codigo_original`` para auditoria.
    """
    if not isinstance(texto, str) or not texto.strip():
        return None, None
    t = texto.strip()
    if not re.fullmatch(r"[A-Za-z0-9]{2,12}", t):
        return t, None
    cand = t.translate(_OCR_DIG)
    if cand == t or not RX_CODIGO.match(cand):
        return t, None
    prefixo_orig = re.match(r"[A-Za-z]*", t).group(0)
    prefixo_cand = re.match(r"[A-Za-z]*", cand).group(0)
    if len(prefixo_cand) >= len(prefixo_orig):
        return t, None
    return cand, t


def quebrar_token(texto) -> list:
    """Separa um token onde o OCR colou varias celulas ('31042090|020|5102TN')."""
    t = str(texto or "").strip()
    if not t:
        return []
    blocos = re.split(r"[|丨]", t)
    partes = []
    for b in blocos:
        b = b.strip()
        if not b:
            continue
        m = re.fullmatch(r"(\d{4,8})([A-Za-z]{1,5})", b)
        if m:
            partes.extend([m.group(1), m.group(2)])
            continue
        m = re.fullmatch(r"([A-Za-z]{1,5})(\d{4,8})", b)
        if m:
            partes.extend([m.group(1), m.group(2)])
            continue
        m = re.fullmatch(r"(\d{8})(\d{1,3})(\d{4})([A-Za-z]{1,5})", b)
        if m:
            partes.extend(list(m.groups()))
            continue
        partes.append(b)
    return partes


def valores_plausiveis(token) -> list:
    """Leituras plausiveis de um token numerico do OCR.

    '48.000'/'48,000' pode ser 48000 (milhar) ou 48,0 (3 decimais): devolve as
    duas para que a relacao quantidade x valor unitario = total escolha.
    """
    vals = []
    v = normalizar_numero(token)
    if v is not None:
        vals.append(float(v))
    m = re.fullmatch(r"(\d{1,3})[.,](\d{3})", token)
    if m:
        alt = float(f"{m.group(1)}.{m.group(2)}")
        if alt not in vals:
            vals.append(alt)
    m2 = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})*)[.,](\d)", token)
    if m2:
        alt = normalizar_numero(f"{m2.group(1)}.{m2.group(2)}0")
        if alt is not None and float(alt) not in vals:
            vals.append(float(alt))
    return vals


def _tokens_numericos(cel, campo) -> list:
    """Tokens numericos de uma celula, em ordem de leitura (y, x)."""
    out = []
    for _y, _x, t in sorted(cel.get(campo, [])):
        for parte in quebrar_token(t):
            out.extend(RX_TOKEN_NUM.findall(parte))
    return out


def resolver_numericos(cel) -> dict:
    """Escolhe quantidade / valor unitario / valor total de um item.

    1. Tenta a identidade aritmetica ``quantidade x valor_unitario = total``
       (unicamente com os numeros lidos, sem inventar nada);
    2. sem solucao, mantem o texto cru de cada celula (a normalizacao numerica
       posterior cuida da conversao) e SINALIZA a incerteza.

    A celula de desconto entra como fonte alternativa do preco unitario (caso
    em que o OCR desloca o preco para a coluna 'DESC').
    """
    bases = {
        "quantidade": _tokens_numericos(cel, "quantidade"),
        "valor_unitario": (_tokens_numericos(cel, "valor_unitario")
                          + _tokens_numericos(cel, "desconto")),
        "valor_total": _tokens_numericos(cel, "valor_total"),
    }
    res = {"quantidade": None, "valor_unitario": None, "valor_total": None,
           "resolvido": False, "alertas": [],
           "cru": {k: " ".join(v) for k, v in bases.items()}}

    melhor = None
    for tq in bases["quantidade"]:
        for tu in bases["valor_unitario"]:
            for tt in bases["valor_total"]:
                for q in valores_plausiveis(tq):
                    if q <= 0:
                        continue
                    for u in valores_plausiveis(tu):
                        if u <= 0:
                            continue
                        for t in valores_plausiveis(tt):
                            if t <= 0:
                                continue
                            if abs(t - q * u) <= max(0.02, 0.002 * t):
                                erro = abs(t - q * u) / t
                                cand = (erro, tq, tu, tt)
                                if melhor is None or cand[0] < melhor[0]:
                                    melhor = cand
    if melhor:
        _, tq, tu, tt = melhor
        res["quantidade"], res["valor_unitario"], res["valor_total"] = tq, tu, tt
        res["resolvido"] = True
        return res

    # sem relacao confirmada: mantem o textual e avisa
    for campo in ("quantidade", "valor_unitario", "valor_total"):
        lst = bases[campo]
        if not lst:
            continue
        if len(lst) == 1:
            res[campo] = lst[0]
        else:
            # celula com varios numeros: preserva o texto cru da celula
            res[campo] = (" ".join(t for _y, _x, t
                                   in sorted(cel.get(campo, [])))
                          or lst[0])
    if any(bases.values()):
        res["alertas"].append(
            "relacao quantidade x valor unitario x total nao confirmada")
    return res


# ---------------------------------------------------------------------------
# Montagem do item
# ---------------------------------------------------------------------------

def _primeiro_por_padrao(texto, rx, corrige=False):
    """Primeiro token do texto que casa com o padrao (com correcao de OCR)."""
    if not texto:
        return None
    partes = []
    for bloco in quebrar_token(texto):
        partes.extend(str(bloco).split())
    for tok in partes:
        if rx.match(tok):
            return tok
    if corrige:
        for tok in partes:
            cand = corrigir_codigo(tok)
            if cand != tok and rx.match(cand):
                return cand
    return None


def _aliquota_implicita(bc_icms, valor_icms):
    """Aliquota (%) implicita no proprio item: 100 x valor ICMS / base ICMS.

    Serve de TESTEMUNHA independente: se duas colunas diferentes (base e valor
    do ICMS) apontam para a mesma aliquota, ela pode ser usada para separar uma
    celula em que o OCR colou o VALOR DO IPI e a ALIQUOTA num unico token.
    """
    bc = normalizar_numero(bc_icms)
    ic = normalizar_numero(valor_icms)
    if bc is None or ic is None or bc <= 0:
        return None
    pct = 100.0 * ic / bc
    return pct if 0.0 <= pct <= 100.0 else None


def recuperar_celulas_fiscais_coladas(prod: dict) -> bool:
    """Separa VALOR DO IPI + ALIQUOTA quando o OCR os colou numa celula so.

    Em boa parte das notas deste lote a ultima celula numerica da linha chega
    concatenada (ex.: ``'0,0017,000'`` = VLR IPI ``0,00`` + ALIQUOTA ``17,00``
    lida como ``17.000``). Nada e adivinhado: a aliquota so e aceita quando
    EXISTE UM UNICO grupo numerico do token igual a aliquota implicita do item
    (100 x valor ICMS / base ICMS). Confirmada a aliquota, o primeiro grupo
    numerico (zero) fica como VALOR DO IPI.

    Devolve ``True`` quando a celula foi recuperada.
    """
    for campo, oposto in (("aliquota", "valor_ipi"),
                          ("valor_ipi", "aliquota")):
        cru = prod.get(campo)
        if not isinstance(cru, str) or not cru.strip():
            continue
        if normalizar_numero(cru) is not None:
            continue                       # o token ja e um numero valido
        if prod.get(oposto) not in (None, ""):
            continue                       # o outro campo ja tem valor lido
        esperada = _aliquota_implicita(prod.get("bc_icms"),
                                       prod.get("valor_icms"))
        if esperada is None:
            continue
        grupos = re.findall(r"\d+", cru)
        if len(grupos) < 2:
            continue
        alvo = int(round(esperada))
        iguais = [g for g in grupos if int(g) == alvo]
        if len(iguais) != 1:               # ambiguo -> nao se mexe
            continue
        ipi = normalizar_numero(grupos[0])
        prod["aliquota"] = f"{esperada:.2f}".replace(".", ",")
        prod["valor_ipi"] = (f"{ipi:.2f}".replace(".", ",")
                             if ipi is not None else None)
        prod.setdefault("alertas", []).append(
            "celula fiscal separada: o OCR colou VALOR DO IPI e ALIQUOTA "
            f"({cru!r}); aliquota confirmada por valor ICMS / base ICMS "
            f"({esperada:.2f}%)")
        return True
    return False


def montar_produto(bruto: dict, pagina=1) -> dict:
    """Transforma as celulas brutas de um item em um dict de produto."""
    cel = bruto.get("_cel") or {}

    def junto(campo):
        return " ".join(t for _y, _x, t in sorted(cel.get(campo, []))).strip()

    def posicao(campo):
        lst = sorted(cel.get(campo, []))
        if not lst:
            return None
        return {"pagina": pagina, "y": round(lst[0][0], 1),
                "x": round(lst[0][1], 1)}

    cod_txt = junto("codigo")
    bruto_codigo = _primeiro_por_padrao(cod_txt, RX_CODIGO, corrige=True)
    if not bruto_codigo:
        # alguns emissores usam codigo puramente numerico
        bruto_codigo = _primeiro_por_padrao(cod_txt, re.compile(r"^\d{3,15}$"))
    codigo, codigo_original = normalizar_codigo(bruto_codigo)
    ncm = _primeiro_por_padrao(junto("ncm"), RX_NCM)
    if ncm:
        ncm = re.sub(r"\D", "", ncm)
    prod = {
        "codigo": codigo,
        "codigo_original": codigo_original,
        "ncm": ncm,
        "cfop": _primeiro_por_padrao(junto("cfop"), RX_CFOP),
        "origem_cst": _primeiro_por_padrao(junto("origem_cst"), RX_ORIGEM),
        "unidade": None,
        "descricao": junto("descricao") or None,
    }
    for u in junto("unidade").upper().split():
        if u in UNIDADES:
            prod["unidade"] = u
            break
    if prod["unidade"] is None:
        # Alguns layouts colam CFOP e unidade no mesmo token
        # (``6101丨TO``). A busca fica restrita às colunas fiscais da linha,
        # nunca à descrição/observações, para não criar unidade a partir de
        # texto livre.
        for campo in ("cfop", "origem_cst", "codigo"):
            for parte in quebrar_token(junto(campo)):
                if parte.upper() in UNIDADES:
                    prod["unidade"] = parte.upper()
                    break
            if prod["unidade"] is not None:
                break

    num = resolver_numericos(cel)
    prod["quantidade"] = num["quantidade"]
    prod["valor_unitario"] = num["valor_unitario"]
    prod["valor_total"] = num["valor_total"]
    prod["_numericos_resolvidos"] = num["resolvido"]
    for campo in ("desconto", "bc_icms", "valor_icms", "valor_ipi", "aliquota",
                  "vtrib"):
        toks = _tokens_numericos(cel, campo)
        prod[campo] = toks[0] if toks else None
    # o OCR as vezes desloca o preco unitario para a coluna DESC
    if prod["valor_unitario"] is None and prod["desconto"]:
        v = normalizar_numero(prod["desconto"])
        if v is not None and v >= 100.0:
            prod["valor_unitario"] = prod["desconto"]
            prod["desconto"] = None
    prod["observacoes"] = list(bruto.get("observacoes") or [])
    prod["lote"] = bruto.get("lote")
    prod["registro_mapa"] = bruto.get("registro_mapa")
    prod["alertas"] = list(num["alertas"])
    # o OCR costuma devolver a ultima celula da linha (VLR IPI + ALIQUOTA)
    # concatenada: tenta separa-la usando a aliquota implicita do item
    recuperar_celulas_fiscais_coladas(prod)
    prod["evidencia"] = {
        "pagina": pagina,
        "metodo": "tabela de produtos reconstruida por linhas/colunas",
        "posicao": posicao("descricao") or posicao("codigo"),
    }
    return prod


def _item_valido(prod: dict) -> bool:
    """Um item so e aceito com descricao textual OU codigo + valor numerico."""
    desc = str(prod.get("descricao") or "")
    if sum(1 for c in desc if c.isalpha()) >= 2:
        return True
    if prod.get("codigo") and (prod.get("quantidade") is not None
                               or prod.get("valor_total") is not None):
        return True
    return False


def extrair_produtos(itens, y_ini, y_fim, pagina, dpi=300.0, largura=None,
                     diagnostico=None):
    """Reconstroi os itens da tabela de produtos (Etapas C, D e E).

    Ver o docstring do modulo para as regras de segmentacao. ``diagnostico``
    (opcional) recebe os detalhes usados na decisao, para rastreio.
    """
    if diagnostico is None:
        diagnostico = {}
    regiao = [e for e in itens
              if e.get("pagina") == pagina
              and y_ini <= e.get("y", 0.0) <= y_fim]
    if not regiao:
        diagnostico["motivo_vazio"] = "regiao de produtos sem tokens"
        return []
    if largura is None:
        xs = [e.get("x", 0.0) for e in itens]
        largura = (max(xs) - min(xs)) if xs else None
    tol = tolerancia_linha(itens, dpi)
    linhas = agrupar_linhas(regiao, tol, dpi)
    colunas, marcados = detectar_colunas(regiao)
    colunas = inferir_colunas_por_dados(regiao, colunas)
    # a ancora inferida da DESCRICAO e o proprio token do cabecalho deformado:
    # ele nao pode virar item (seria um produto inventado)
    for c in colunas:
        if c.get("inferida") and c["nome"] == "descricao" and c.get("token_id"):
            marcados.add(c["token_id"])
    limite = distancia_maxima(colunas, largura) * 1.6
    diagnostico["tolerancia_linha"] = round(tol, 2)
    diagnostico["colunas"] = sorted(c["nome"] for c in colunas)
    diagnostico["colunas_inferidas"] = [c["nome"] for c in colunas
                                        if c.get("inferida")]
    diagnostico["linhas"] = len(linhas)

    produtos = []
    atual = None
    pendente = None
    modo_obs = False
    for linha in linhas:
        tokens = [e for e in linha
                  if id(e) not in marcados
                  and str(e.get("texto") or "").strip()
                  and not eh_rotulo_secao(e.get("texto"))]
        if not tokens:
            continue
        cel = atribuir_colunas(tokens, colunas, limite)
        for e in tokens:  # tokens fora do limite de qualquer ancora
            x = e.get("x", 0.0)
            if any(abs(x - c["x"]) <= limite for c in colunas):
                continue
            nome = campo_por_area(e, colunas)
            if nome:
                cel.setdefault(nome, []).append(
                    (e.get("y", 0.0), x, str(e.get("texto") or "")))
        if not cel:
            continue
        texto_desc = " ".join(t for _y, _x, t
                              in sorted(cel.get("descricao", [])))
        desc_limpa, obs_colada = (separar_observacao(texto_desc)
                                  if texto_desc else (None, None))
        numericos = sum(1 for n in CAMPOS_NUMERICOS if n in cel)
        assinatura = bool("codigo" in cel or numericos >= 1
                          or "ncm" in cel or "unidade" in cel)

        if texto_desc and texto_administrativo(texto_desc):
            if atual is not None:
                extrair_obs_adicionais(atual, texto_desc)
            continue

        # (1) linha apenas de observacao - nunca e um item
        if not assinatura and (obs_colada or not desc_limpa
                               or eh_observacao(texto_desc)):
            if atual is not None:
                if texto_desc:
                    extrair_obs_adicionais(atual, texto_desc)
                for n, v in cel.items():
                    if n in CAMPOS_NUMERICOS:
                        atual["_cel"].setdefault(n, []).extend(v)
            if desc_limpa or obs_colada:
                modo_obs = True
            continue
        if atual is None and assinatura and not desc_limpa:
            # Alguns DANFEs imprimem primeiro a linha numerica e somente na
            # linha seguinte a descricao. Mantemos a evidencia curta pendente
            # para anexá-la ao proximo texto comercial, em vez de descartá-la
            # ou criar item a partir de imposto/observacao.
            if any(n in cel for n in ("codigo", "ncm", "cfop", "unidade",
                                      "quantidade", "valor_total")):
                pendente = {"_cel": {}, "observacoes": []}
                for n, v in cel.items():
                    pendente["_cel"].setdefault(n, []).extend(v)
            continue
        if modo_obs and not assinatura:
            continue

        # (2) item com observacao colada na propria descricao
        if obs_colada and desc_limpa:
            partes = sorted(cel.get("descricao", []))
            if partes:
                cel["descricao"] = [(partes[0][0], partes[0][1], desc_limpa)]

        # (3) abre um novo item? (exige descricao com conteudo textual)
        inicio = False
        if "codigo" in cel and desc_limpa:
            inicio = True
        elif desc_limpa and (numericos >= 1 or "ncm" in cel
                             or "unidade" in cel):
            inicio = True
        elif (atual is None and len(compacto(desc_limpa)) >= 5
              and not texto_administrativo(desc_limpa)):
            inicio = True
        if inicio:
            if atual is not None:
                produtos.append(atual)
            atual = {"_cel": {}, "observacoes": []}
            if pendente is not None:
                for n, v in pendente.get("_cel", {}).items():
                    atual["_cel"].setdefault(n, []).extend(v)
                pendente = None
            if obs_colada:
                extrair_obs_adicionais(atual, obs_colada)
            modo_obs = bool(obs_colada)
        elif atual is None:
            continue
        for n, v in cel.items():
            atual["_cel"].setdefault(n, []).extend(v)
    if atual is not None:
        produtos.append(atual)

    saida = []
    for bruto in produtos:
        prod = montar_produto(bruto, pagina)
        if not _item_valido(prod):
            diagnostico.setdefault("itens_descartados", []).append(
                {"motivo": "sem descricao textual nem codigo+valor",
                 "codigo": prod.get("codigo"),
                 "descricao": prod.get("descricao"),
                 "quantidade": prod.get("quantidade")})
            continue
        saida.append(prod)
    return saida


def extrair_produtos_do_documento(itens, dpi=300.0, diagnostico=None) -> list:
    """Extrai os itens de TODAS as paginas da regiao de produtos do DANFE."""
    regioes = regioes_produtos(itens)
    if not regioes:
        if diagnostico is not None:
            diagnostico["motivo_vazio"] = ("rotulos de secao de produtos/"
                                           "dados adicionais nao encontrados")
        return []
    xs = [e.get("x", 0.0) for e in itens]
    largura = (max(xs) - min(xs)) if xs else None
    produtos = []
    for ini, fim, pagina in regioes:
        produtos.extend(extrair_produtos(itens, ini, fim, pagina, dpi=dpi,
                                        largura=largura, diagnostico=diagnostico))
    return produtos

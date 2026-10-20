# -*- coding: utf-8 -*-
"""Leitura estruturada de XML de NF-e (nfeProc / NFe / infNFe).

Objetivo
--------
Extrair os dados da nota direto do XML OFICIAL (sem OCR, sem interpretacao
espacial) e devolver o MESMO formato de registro usado pelo pipeline de PDF
(``core/extrair_notas.py``), de modo que:

* o CSV e a mesclagem no JSON acumulador continuem funcionando sem mudancas;
* exista um JSON separado, somente com as notas lidas de XML
  (``notas_fiscais_xml.json``), incluindo a arvore completa do XML em ``xml``.

Diferencas em relacao ao PDF
----------------------------
* ``origem_texto`` = ``"xml"``;
* ``chave_valida`` depende apenas do DV (a chave vem do proprio documento,
  nao do OCR) - a conferencia cruzada fica registrada em ``chave_confirmacao``;
* valores numericos ja sao floats (o XML usa ponto decimal, portanto NAO passa
  pela normalizacao pt-BR do OCR);
* ``paginas`` e ``None`` (o XML nao tem paginas).

Uso pela interface: ``NF_reader.processar_pasta``.
Uso pela linha de comando::

    python core/extrair_xml.py --raiz PASTA [--json notas_fiscais_xml.json]
"""

from __future__ import annotations

import argparse
import re
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

try:  # executado como pacote: core.extrair_xml
    from .classificador_produtos import classificar
    from .extrair_notas import (avaliar_completude, chave_do_registro,
                                hash_do_arquivo, salvar_json)
    from .rastreio import configurar_log, log
    from .tabela_produtos import RX_LOTE, RX_REG_MAPA, UNIDADES_VOLUME
    from .validar_fiscal import (avaliar_chave, decompor_chave, formatar_cnpj,
                                 montar_contexto, validar_consistencia,
                                 validar_dv)
except ImportError:  # execucao direta: python core/extrair_xml.py
    from classificador_produtos import classificar
    from extrair_notas import (avaliar_completude, chave_do_registro,
                               hash_do_arquivo, salvar_json)
    from rastreio import configurar_log, log
    from tabela_produtos import RX_LOTE, RX_REG_MAPA, UNIDADES_VOLUME
    from validar_fiscal import (avaliar_chave, decompor_chave, formatar_cnpj,
                                montar_contexto, validar_consistencia,
                                validar_dv)

NOME_ARQUIVO_XML_JSON = "notas_fiscais_xml.json"

OPCOES_PAGAMENTO = {
    "01": "Dinheiro", "02": "Cheque", "03": "Cartao de credito",
    "04": "Cartao de debito", "05": "Credito loja", "10": "Vale alimentacao",
    "11": "Vale refeicao", "12": "Vale presente", "13": "Vale combustivel",
    "15": "Boleto", "16": "Deposito bancario", "17": "PIX",
    "18": "Transferencia bancaria", "19": "Programa de fidelidade",
    "90": "Sem pagamento", "99": "Outros",
}



# ---------------------------------------------------------------------------
# Utilitarios de XML (namespace-agnosticos)
# ---------------------------------------------------------------------------

def _tag(elemento) -> str:
    """Nome local da tag, ignorando o namespace (``{...}infNFe`` -> infNFe)."""
    return elemento.tag.rsplit("}", 1)[-1] if elemento.tag else ""


def _filho(elemento, *nomes):
    """Primeiro filho direto cuja tag local esta em ``nomes``."""
    if elemento is None:
        return None
    for filho in elemento:
        if _tag(filho) in nomes:
            return filho
    return None


def _filhos(elemento, *nomes):
    if elemento is None:
        return []
    return [filho for filho in elemento if _tag(filho) in nomes]


def _texto(elemento, *caminho) -> str | None:
    """Texto de um caminho de tags (ex.: ``_texto(ide, "nNF")``)."""
    atual = elemento
    for nome in caminho:
        atual = _filho(atual, nome)
        if atual is None:
            return None
    valor = (atual.text or "").strip()
    return valor or None


def _buscar(elemento, nome):
    """Primeiro descendente com a tag local informada."""
    if elemento is None:
        return None
    for descendente in elemento.iter():
        if _tag(descendente) == nome:
            return descendente
    return None


def _num(valor):
    """Texto do XML -> float (aceita ponto ou virgula decimal)."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip().replace(" ", "")
    if not texto:
        return None
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return None


_REG_DATA = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?")


def _data(valor_iso) -> str | None:
    """``2021-12-02T07:45:31-03:00`` -> ``02/12/2021``."""
    m = _REG_DATA.match(str(valor_iso or "").strip())
    if not m:
        return None
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"


def _hora(valor_iso) -> str | None:
    """``2021-12-02T07:45:31-03:00`` -> ``07:45:31``."""
    m = _REG_DATA.match(str(valor_iso or "").strip())
    if not m or m.group(4) is None:
        return None
    return f"{m.group(4)}:{m.group(5)}:{m.group(6) or '00'}"


def _documento_formatado(valor) -> str | None:
    """CNPJ (14) / CPF (11) formatado; qualquer outro documento intacto."""
    if not valor:
        return None
    digitos = re.sub(r"\D", "", str(valor))
    if len(digitos) == 14:
        return formatar_cnpj(digitos)
    if len(digitos) == 11:
        return f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"
    return str(valor).strip() or None


def _endereco(ender) -> str | None:
    """Monta ``logradouro, numero - bairro`` (como no DANFE)."""
    if ender is None:
        return None
    logradouro = _texto(ender, "xLgr")
    numero = _texto(ender, "nro")
    bairro = _texto(ender, "xBairro")
    if logradouro and numero:
        primeiro = f"{logradouro}, {numero}"
    else:
        primeiro = logradouro
    if primeiro and bairro:
        return f"{primeiro} - {bairro}"
    return primeiro or bairro


# ---------------------------------------------------------------------------
# Arvore completa do XML (para o JSON exclusivo de XML)
# ---------------------------------------------------------------------------

def elemento_para_dict(elemento):
    """Converte um ``Element`` em dict/list preservando TODOS os dados.

    * tags repetidas viram lista;
    * atributos ficam em ``"@atributos"``;
    * folhas viram texto (ou ``None`` quando vazias).
    """
    if elemento is None:
        return None

    filhos = list(elemento)
    texto = (elemento.text or "").strip()

    if not filhos:
        if elemento.attrib:
            return {"@atributos": dict(elemento.attrib),
                    "texto": texto or None}
        return texto

    resultado = {}
    if elemento.attrib:
        resultado["@atributos"] = dict(elemento.attrib)
    for filho in filhos:
        chave = _tag(filho)
        valor = elemento_para_dict(filho)
        if chave in resultado:
            if not isinstance(resultado[chave], list):
                resultado[chave] = [resultado[chave]]
            resultado[chave].append(valor)
        else:
            resultado[chave] = valor
    if texto:
        resultado["#texto"] = texto
    return resultado


def ler_xml(caminho):
    """Le o XML e devolve ``(raiz, infNFe, infProt, infNFeSupl)``.

    Aceita ``nfeProc`` (NFe + protNFe), ``NFe`` isolada e arquivos com ou sem
    namespace. Levanta ``ValueError`` quando o XML nao tem ``infNFe``.
    """
    with open(caminho, "rb") as arquivo:
        conteudo = arquivo.read()

    try:
        raiz = ET.fromstring(conteudo)
    except ET.ParseError as erro:
        raise ValueError(f"XML invalido: {erro}") from erro

    inf_nfe = _buscar(raiz, "infNFe")
    if inf_nfe is None:
        raise ValueError(
            "XML sem o bloco <infNFe> (nao parece ser uma NF-e)")

    inf_prot = _buscar(raiz, "infProt")
    supl = _buscar(raiz, "infNFeSupl")
    return raiz, inf_nfe, inf_prot, supl


def extrair_dados_xml(caminho) -> dict:
    """Todos os dados do XML em formato JSON (estrutura fiel ao documento)."""
    raiz, inf_nfe, inf_prot, supl = ler_xml(caminho)
    return montar_dados_xml(raiz, inf_nfe, inf_prot, supl)


def montar_dados_xml(raiz, inf_nfe, inf_prot=None, supl=None) -> dict:
    """Monta o bloco ``xml`` (arvore completa) a partir dos elementos lidos."""
    ide = _filho(inf_nfe, "ide")
    dados = {
        "versao": inf_nfe.attrib.get("versao"),
        "id": inf_nfe.attrib.get("Id"),
        "chave_de_acesso": (
            re.sub(r"\D", "", inf_nfe.attrib.get("Id", ""))[-44:]
            or _texto(inf_prot, "chNFe")
        ),
        "ide": elemento_para_dict(ide) if ide is not None else None,
        "emit": elemento_para_dict(_filho(inf_nfe, "emit")),
        "dest": elemento_para_dict(_filho(inf_nfe, "dest")),
        "itens": [elemento_para_dict(det)
                  for det in _filhos(inf_nfe, "det")],
        "total": elemento_para_dict(_filho(inf_nfe, "total")),
        "transp": elemento_para_dict(_filho(inf_nfe, "transp")),
        "cobr": elemento_para_dict(_filho(inf_nfe, "cobr")),
        "pag": elemento_para_dict(_filho(inf_nfe, "pag")),
        "infAdic": elemento_para_dict(_filho(inf_nfe, "infAdic")),
        "infNFeSupl": elemento_para_dict(supl),
        "protNFe": elemento_para_dict(_buscar(raiz, "protNFe")),
        "raiz": _tag(raiz),
    }

    # blocos eventuais nao cobertos acima (exporta, retirada, entrega, ...)
    conhecidos = {"ide", "emit", "dest", "det", "total", "transp", "cobr",
                  "pag", "infAdic", "infRespTec", "autXML"}
    outros = {}
    for filho in inf_nfe:
        nome = _tag(filho)
        if nome in conhecidos:
            continue
        outros[nome] = elemento_para_dict(filho)
    if outros:
        dados["outros"] = outros

    return dados


# ---------------------------------------------------------------------------
# Produtos (mesmo formato do pipeline de PDF)
# ---------------------------------------------------------------------------

def _grupo_icms(imposto):
    """Retorna o grupo especifico do ICMS (ICMS00, ICMSST, ICMSSN102, ...)."""
    icms = _filho(imposto, "ICMS")
    if icms is None:
        return None
    for filho in icms:
        return filho
    return None


def _valores_imposto(det) -> dict:
    """ICMS/IPI/PIS/COFINS do item, no formato usado pelo CSV/JSON."""
    imposto = _filho(det, "imposto")
    grupo = _grupo_icms(imposto)
    ipi = _filho(imposto, "IPI")
    ipi_trib = _filho(ipi, "IPITrib")
    if ipi_trib is None:
        ipi_trib = ipi

    origem = _texto(grupo, "orig")
    cst = _texto(grupo, "CST") or _texto(grupo, "CSOSN")
    origem_cst = "/".join(p for p in (origem, cst) if p) or None

    return {
        "origem_cst": origem_cst,
        "bc_icms": _num(_texto(grupo, "vBC")),
        "valor_icms": _num(_texto(grupo, "vICMS")),
        "aliquota": _num(_texto(grupo, "pICMS")),
        "valor_ipi": _num(_texto(ipi_trib, "vIPI")),
        "aliquota_ipi": _num(_texto(ipi_trib, "pIPI")),
        "valor_total_tributos": _num(_texto(imposto, "vTotTrib")),
        "cst_icms": cst,
        "origem_icms": origem,
        "modalidade_bc_icms": _texto(grupo, "modBC"),
        "cst_ipi": _texto(ipi_trib, "CST"),
        "cst_pis": _texto(_filho(imposto, "PIS"), "PISOutr", "CST")
                   or _texto(_filho(imposto, "PIS"), "PISAliq", "CST")
                   or _texto(_filho(imposto, "PIS"), "PISNT", "CST")
                   or _texto(_filho(imposto, "PIS"), "PISQtde", "CST"),
        "cst_cofins": _texto(_filho(imposto, "COFINS"), "COFINSOutr", "CST")
                      or _texto(_filho(imposto, "COFINS"), "COFINSAliq", "CST")
                      or _texto(_filho(imposto, "COFINS"), "COFINSNT", "CST")
                      or _texto(_filho(imposto, "COFINS"), "COFINSQtde",
                                "CST"),
    }


def _produto_xml(det, numero_item) -> dict:
    """Item ``<det>`` -> registro de produto (mesmas chaves do PDF)."""
    prod = _filho(det, "prod")
    if prod is None:
        prod = det
    imposto = _valores_imposto(det)

    codigo = _texto(prod, "cProd")
    descricao = _texto(prod, "xProd")
    unidade = _texto(prod, "uCom") or _texto(prod, "uTrib")
    produto = {
        "codigo": codigo,
        "codigo_original": codigo,
        "ncm": _texto(prod, "NCM"),
        "cfop": _texto(prod, "CFOP"),
        "origem_cst": imposto["origem_cst"],
        "unidade": unidade.upper() if unidade else None,
        "descricao": descricao,
        "quantidade": _num(_texto(prod, "qCom"))
                      if _texto(prod, "qCom") else _num(_texto(prod, "qTrib")),
        "valor_unitario": _num(_texto(prod, "vUnCom"))
                          if _texto(prod, "vUnCom") else _num(
                              _texto(prod, "vUnTrib")),
        "valor_total": _num(_texto(prod, "vProd")),
        "desconto": _num(_texto(prod, "vDesc")),
        "bc_icms": imposto["bc_icms"],
        "valor_icms": imposto["valor_icms"],
        "valor_ipi": imposto["valor_ipi"],
        "aliquota": imposto["aliquota"],
        "vtrib": imposto["valor_total_tributos"],
        "observacoes": [],
        "lote": None,
        "registro_mapa": None,
        "alertas": [],
        "numero_item": str(numero_item) if numero_item is not None else None,
        "codigo_ean": _texto(prod, "cEAN"),
        "ncm_original": _texto(prod, "NCM"),
        "unidade_tributavel": _texto(prod, "uTrib"),
        "quantidade_tributavel": _num(_texto(prod, "qTrib")),
        "valor_unitario_tributavel": _num(_texto(prod, "vUnTrib")),
        "informacoes_adicionais": _texto(det, "infAdProd"),
        "impostos": {k: v for k, v in imposto.items()},
        "evidencia": {
            "pagina": None,
            "metodo": "XML da NF-e (tags <det>/<prod>/<imposto>)",
            "posicao": None,
        },
    }

    texto_item = " ".join(p for p in (descricao, produto["informacoes_adicionais"])
                          if p)
    if texto_item and not produto["lote"]:
        m = RX_LOTE.search(texto_item)
        if m:
            produto["lote"] = m.group(1).strip(" .;-")
    if texto_item and not produto["registro_mapa"]:
        m = RX_REG_MAPA.search(texto_item)
        if m:
            produto["registro_mapa"] = m.group(1).strip(" .;-")

    return produto


def _classificar_produto(produto: dict) -> dict:
    """Aplica a mesma classificacao de produto usada no pipeline de PDF."""
    classif = classificar(
        produto.get("descricao"),
        ncm=produto.get("ncm"),
        codigo=produto.get("codigo"),
        unidade=produto.get("unidade"),
    )
    produto["descricao_original"] = classif["descricao_original"]
    produto["nome_produto_normalizado"] = classif["nome_produto_normalizado"]
    produto["categoria"] = classif["categoria"]
    produto["subcategoria"] = classif["subcategoria"]
    produto["formulacao"] = classif["formulacao"]
    produto["confianca_classificacao"] = classif["confianca_classificacao"]
    produto["caracteristicas"] = classif["caracteristicas"]
    produto["evidencias_classificacao"] = classif["evidencias"]
    produto["revisao_manual"] = classif["revisao_manual"]
    produto["valores_coerentes"] = True
    return produto


# ---------------------------------------------------------------------------
# Blocos da nota (emitente, destinatario, transporte, totais)
# ---------------------------------------------------------------------------

def _blocos_xml(inf_nfe) -> dict:
    """Extrai os blocos da nota no MESMO formato do pipeline de PDF."""
    ide = _filho(inf_nfe, "ide")
    emit = _filho(inf_nfe, "emit")
    ender_emit = _filho(emit, "enderEmit")
    dest = _filho(inf_nfe, "dest")
    ender_dest = _filho(dest, "enderDest")
    transp = _filho(inf_nfe, "transp")
    transporta = _filho(transp, "transporta")
    veiculo = _filho(transp, "veicTransp")
    totais = _filho(_filho(inf_nfe, "total"), "ICMSTot")

    documento_emit = _texto(emit, "CNPJ") or _texto(emit, "CPF")
    documento_dest = _texto(dest, "CNPJ") or _texto(dest, "CPF")
    documento_transp = _texto(transporta, "CNPJ") or _texto(transporta, "CPF")

    emitente = {
        "cnpj_cpf": _documento_formatado(documento_emit),
        "cnpj_cpf_formatado": _documento_formatado(documento_emit),
        "razao_social": _texto(emit, "xNome"),
        "nome_fantasia": _texto(emit, "xFant"),
        "inscricao_estadual": _texto(emit, "IE"),
        "uf": _texto(ender_emit, "UF"),
        "endereco": _endereco(ender_emit),
        "municipio": _texto(ender_emit, "xMun"),
        "cep": _texto(ender_emit, "CEP"),
        "telefone": _texto(ender_emit, "fone"),
        "crt": _texto(emit, "CRT"),
    }

    destinatario = {
        "nome": _texto(dest, "xNome"),
        "cnpj_cpf": _documento_formatado(documento_dest),
        "cnpj_cpf_formatado": _documento_formatado(documento_dest),
        "endereco": _endereco(ender_dest),
        "municipio": _texto(ender_dest, "xMun"),
        "uf": _texto(ender_dest, "UF"),
        "cep": _texto(ender_dest, "CEP"),
        "pais": _texto(ender_dest, "xPais"),
        "telefono": _texto(ender_dest, "fone"),
        "inscricao_estadual": _texto(dest, "IE"),
        "email": _texto(dest, "email"),
    }

    transportadora = {
        "razao_social": _texto(transporta, "xNome"),
        "cnpj_cpf": _documento_formatado(documento_transp),
        "placa": _texto(veiculo, "placa") or _texto(transp, "placa"),
        "uf": _texto(veiculo, "UF"),
        "inscricao_estadual": _texto(transporta, "IE"),
        "municipio": _texto(transporta, "xMun"),
        "endereco": _texto(transporta, "xEnder"),
        "modalidade_frete": _texto(transp, "modFrete"),
    }

    volumes = []
    for vol in _filhos(transp, "vol"):
        volumes.append({
            "quantidade": _num(_texto(vol, "qVol")),
            "especie": _texto(vol, "esp"),
            "marca": _texto(vol, "marca"),
            "numeracao": _texto(vol, "nVol"),
            "peso_liquido": _num(_texto(vol, "pesoL")),
            "peso_bruto": _num(_texto(vol, "pesoB")),
        })

    def _somar(campo):
        valores = [v.get(campo) for v in volumes
                   if isinstance(v.get(campo), (int, float))]
        return round(sum(valores), 4) if valores else None

    pagamentos = []
    for det_pag in _filhos(_filho(inf_nfe, "pag"), "detPag"):
        codigo = _texto(det_pag, "tPag")
        pagamentos.append({
            "tipo": codigo,
            "descricao": OPCOES_PAGAMENTO.get(codigo or "", None),
            "valor": _num(_texto(det_pag, "vPag")),
            "data": _data(_texto(det_pag, "dPag")),
            "cnpj_credenciadora": _texto(det_pag, "CNPJ"),
            "bandeira": _texto(det_pag, "tBand"),
        })

    inf_adic = _filho(inf_nfe, "infAdic")
    dados_adicionais = " | ".join(
        parte for parte in (
            _texto(inf_adic, "infAdFisco"),
            _texto(inf_adic, "infCpl"),
        ) if parte
    ) or None

    return {
        "ide": ide,
        "totais": totais,
        "emitente": emitente,
        "destinatario": destinatario,
        "transportadora": transportadora,
        "volumes": volumes,
        "peso_bruto": _somar("peso_bruto"),
        "peso_liquido": _somar("peso_liquido"),
        "pagamentos": pagamentos,
        "dados_adicionais": dados_adicionais,
        "observacoes_contribuinte": _texto(inf_adic, "infCpl"),
    }


# ---------------------------------------------------------------------------
# Registro completo da nota
# ---------------------------------------------------------------------------

AMBIENTE_NFE = {"1": "producao", "2": "homologacao"}
TIPO_OPERACAO_NFE = {"0": "entrada", "1": "saida"}
FINALIDADE_NFE = {"1": "normal", "2": "complementar", "3": "ajuste",
                  "4": "devolucao"}


def _chave_do_xml(inf_nfe, inf_prot) -> str | None:
    """Chave de 44 digitos: atributo ``Id`` do infNFe ou ``chNFe`` do protocolo."""
    bruto = re.sub(r"\D", "", inf_nfe.attrib.get("Id", "") or "")
    if len(bruto) >= 44:
        return bruto[-44:]
    protocolo = re.sub(r"\D", "", _texto(inf_prot, "chNFe") or "")
    if len(protocolo) == 44:
        return protocolo
    return None


def _montar_info_xml(caminho, raiz, inf_nfe, inf_prot, supl,
                     arquivo_rel, dados_xml=None) -> dict:
    """Monta o registro da nota (formato do PDF) a partir do XML."""
    blocos = _blocos_xml(inf_nfe)
    ide = blocos["ide"]
    totais = blocos["totais"]
    emitente = blocos["emitente"]
    destinatario = blocos["destinatario"]

    produtos = [
        _classificar_produto(_produto_xml(det, det.attrib.get("nItem")))
        for det in _filhos(inf_nfe, "det")
    ]

    chave = _chave_do_xml(inf_nfe, inf_prot)
    dec = decompor_chave(chave) if chave else None

    data_emissao = _data(_texto(ide, "dhEmi") or _texto(ide, "dEmi"))
    dh_saida = _texto(ide, "dhSaiEnt") or _texto(ide, "dSaiEnt")
    numero = _texto(ide, "nNF")
    serie = _texto(ide, "serie")

    valor_nota = _num(_texto(totais, "vNF"))
    if valor_nota is None:
        soma = [p.get("valor_total") for p in produtos
                if isinstance(p.get("valor_total"), (int, float))]
        valor_nota = round(sum(soma), 2) if soma else None

    quantidade_volume = [
        p.get("quantidade") for p in produtos
        if p.get("unidade") in UNIDADES_VOLUME
        and isinstance(p.get("quantidade"), (int, float))
    ]

    ambiente = _texto(ide, "tpAmb")
    tipo = _texto(ide, "tpNF")
    finalidade = _texto(ide, "finNFe")

    info = {
        "arquivo": str(arquivo_rel).replace("\\", "/"),
        "caminho_relativo": str(arquivo_rel).replace("\\", "/"),
        "fonte_dados": "xml",
        "origem_texto": "xml",
        "paginas": None,
        "modelo": "NF-e (XML)",
        "versao_xml": inf_nfe.attrib.get("versao"),
        "chave_de_acesso": chave,
        "chave_valida": bool(chave and validar_dv(chave)),
        "chave_metodo": "XML (infNFe/@Id ou protNFe/infProt/chNFe)",
        "chave_confianca": 1.0 if chave else None,
        "chave_candidatos": [],
        "chave_uf": dec.get("uf") if dec else None,
        "chave_cnpj_emitente": dec.get("cnpj") if dec else None,
        "chave_ano_mes": dec.get("aamm") if dec else None,
        "numero_nota": numero,
        "numero_nota_normalizado": int(re.sub(r"\D", "", numero))
                                   if numero and re.sub(r"\D", "", numero)
                                   else None,
        "serie": serie,
        "data_emissao": data_emissao,
        "data_entrada_saida": _data(dh_saida),
        "hora_entrada_saida": _hora(dh_saida),
        "data_autorizacao": _data(_texto(inf_prot, "dhRecbto")),
        "valor_da_nota": valor_nota,
        "valor_total_dos_produtos": _num(_texto(totais, "vProd")),
        "valor_frete": _num(_texto(totais, "vFrete")),
        "valor_seguro": _num(_texto(totais, "vSeg")),
        "valor_desconto": _num(_texto(totais, "vDesc")),
        "valor_icms_total": _num(_texto(totais, "vICMS")),
        "valor_icms_st_total": _num(_texto(totais, "vST")),
        "valor_ipi_total": _num(_texto(totais, "vIPI")),
        "valor_pis_total": _num(_texto(totais, "vPIS")),
        "valor_cofins_total": _num(_texto(totais, "vCOFINS")),
        "valor_aproximado_tributos": _num(_texto(totais, "vTotTrib")),
        "natureza_da_operacao": _texto(ide, "natOp"),
        "protocolo_autorizacao": _texto(inf_prot, "nProt"),
        "protocolo_status": " ".join(
            p for p in (_texto(inf_prot, "cStat"),
                        _texto(inf_prot, "xMotivo")) if p) or None,
        "ambiente": AMBIENTE_NFE.get(ambiente or "", ambiente),
        "tipo_operacao": TIPO_OPERACAO_NFE.get(tipo or "", tipo),
        "finalidade": FINALIDADE_NFE.get(finalidade or "", finalidade),
        "tipo_emissao": _texto(ide, "tpEmis"),
        "presenca_comprador": _texto(ide, "indPres"),
        "consumidor_final": _texto(ide, "indFinal"),
        "qr": _texto(supl, "qrCode"),
        "url_consulta": _texto(supl, "urlChave"),
        "emitente": emitente,
        "destinatario": destinatario,
        "transportadora": blocos["transportadora"],
        "volumes": blocos["volumes"],
        "peso_bruto": blocos["peso_bruto"],
        "peso_liquido": blocos["peso_liquido"],
        "volume_litros": (round(sum(quantidade_volume), 3)
                          if quantidade_volume else None),
        "pagamentos": blocos["pagamentos"],
        "dados_adicionais": blocos["dados_adicionais"],
        "produtos": produtos,
        "alertas": [],
    }
    return info


def _finalizar_info_xml(caminho, info, raiz, inf_nfe, inf_prot, supl,
                        dados_xml=None) -> dict:
    """Validacao, auditoria, status e bloco ``xml`` do registro."""
    chave = info.get("chave_de_acesso")
    emitente = info.get("emitente") or {}

    ctx = montar_contexto(
        cnpjs=[emitente.get("cnpj_cpf")],
        numero=info.get("numero_nota"),
        serie=info.get("serie"),
        data_emissao=info.get("data_emissao"),
        uf_emitente=emitente.get("uf"),
    )
    confirmacao = (avaliar_chave(chave, ctx) if chave
                   else {"valida": False, "checks": {},
                         "motivos": ["chave ausente"], "score": 0})
    checks = {str(k): bool(v)
              for k, v in (confirmacao.get("checks") or {}).items()}
    info["chave_confirmacao"] = {
        "valida": bool(confirmacao.get("valida")),
        "score": confirmacao.get("score"),
        "checks": checks,
        "motivos": list(confirmacao.get("motivos") or []),
    }

    alertas = []
    if not chave:
        alertas.append(
            "XML sem chave de acesso (infNFe/@Id e protNFe/chNFe ausentes)")
    elif not validar_dv(chave):
        alertas.append("chave de acesso do XML com DV invalido")

    for campo, mensagem in (
        ("numero", "numero da nota (nNF) difere do numero embutido na chave"),
        ("serie", "serie do XML difere da serie embutida na chave"),
        ("cnpj", "CNPJ do emitente difere do CNPJ embutido na chave"),
        ("uf", "UF do emitente difere da UF embutida na chave"),
    ):
        if checks.get(campo) is False:
            alertas.append(mensagem)

    consistencia = validar_consistencia(info)
    info["alertas"] = list(dict.fromkeys(
        alertas
        + list(info.get("alertas") or [])
        + list(consistencia.get("alertas") or [])))
    info["peso_estimado_kg"] = consistencia.get("peso_estimado_kg")
    info["alertas_por_item"] = consistencia.get("por_produto") or []

    status, motivo = avaliar_completude(info, info.get("chave_valida"))
    info["status_extracao"] = status
    if motivo:
        info["motivo_extracao_parcial"] = motivo
    info["revisao_manual"] = bool(info.get("alertas")) or any(
        (p or {}).get("revisao_manual") for p in (info.get("produtos") or []))

    info["hash_arquivo"] = hash_do_arquivo(caminho)
    info["id_documento"] = (
        f"{Path(info.get('arquivo') or '').stem}-"
        f"{str(info.get('hash_arquivo') or '')[:12]}"
    )

    ide = _filho(inf_nfe, "ide")
    totais = _filho(_filho(inf_nfe, "total"), "ICMSTot")
    volume = _filho(_filho(inf_nfe, "transp"), "vol")
    info["auditoria"] = {
        "chave_de_acesso": {
            "valor_original": chave,
            "valor": chave,
            "valor_normalizado": chave,
            "metodo": "atributo Id do <infNFe> (XML)",
        },
        "numero_nota": {
            "valor_original": _texto(ide, "nNF"),
            "valor": info.get("numero_nota"),
            "valor_normalizado": info.get("numero_nota_normalizado"),
            "metodo": "tag <ide><nNF>",
        },
        "serie": {
            "valor_original": _texto(ide, "serie"),
            "valor": info.get("serie"),
            "valor_normalizado": info.get("serie"),
            "metodo": "tag <ide><serie>",
        },
        "valor_da_nota": {
            "valor_original": _texto(totais, "vNF"),
            "valor": info.get("valor_da_nota"),
            "valor_normalizado": info.get("valor_da_nota"),
            "metodo": "tag <total><ICMSTot><vNF>",
        },
        "peso_bruto": {
            "valor_original": _texto(volume, "pesoB"),
            "valor": info.get("peso_bruto"),
            "valor_normalizado": info.get("peso_bruto"),
            "metodo": "tag <transp><vol><pesoB> (soma dos volumes)",
        },
        "peso_liquido": {
            "valor_original": _texto(volume, "pesoL"),
            "valor": info.get("peso_liquido"),
            "valor_normalizado": info.get("peso_liquido"),
            "metodo": "tag <transp><vol><pesoL> (soma dos volumes)",
        },
        "produtos": [
            {
                "item": indice,
                "codigo": p.get("codigo"),
                "descricao_original": p.get("descricao_original"),
                "nome_produto_normalizado": p.get("nome_produto_normalizado"),
                "categoria": p.get("categoria"),
                "subcategoria": p.get("subcategoria"),
                "confianca_classificacao": p.get("confianca_classificacao"),
                "evidencia": p.get("evidencia"),
            }
            for indice, p in enumerate(info.get("produtos") or [], 1)
        ],
        "tabela_produtos": {
            "metodo": "tags <det><prod> e <det><imposto> do XML",
            "itens": len(info.get("produtos") or []),
        },
        "chave_confirmacao": info["chave_confirmacao"],
    }

    info["xml"] = (dados_xml if dados_xml is not None
                   else montar_dados_xml(raiz, inf_nfe, inf_prot, supl))
    return info


# ---------------------------------------------------------------------------
# API do pipeline
# ---------------------------------------------------------------------------

def processar_xml(caminho, raiz):
    """Processa um XML: ``(info, chave_registro, chave_valida, motivo, rev)``.

    Mesma assinatura/devolucao de ``extrair_notas.processar_pdf`` para que o
    orquestrador trate PDF e XML de forma uniforme.
    """
    caminho = Path(caminho)
    rel = str(caminho.relative_to(raiz))
    log.info("%s | inicio de extracao XML", rel)

    try:
        raiz_xml, inf_nfe, inf_prot, supl = ler_xml(caminho)
    except Exception as erro:  # noqa: BLE001
        log.error("%s | XML invalido: %s", rel, erro)
        return None, None, False, f"XML invalido: {erro}", []

    try:
        dados_xml = montar_dados_xml(raiz_xml, inf_nfe, inf_prot, supl)
        info = _montar_info_xml(caminho, raiz_xml, inf_nfe, inf_prot, supl,
                                rel, dados_xml=dados_xml)
        info = _finalizar_info_xml(caminho, info, raiz_xml, inf_nfe, inf_prot,
                                   supl, dados_xml=dados_xml)
    except Exception as erro:  # noqa: BLE001
        traceback.print_exc()
        log.error("%s | erro ao interpretar o XML: %s", rel, erro,
                  exc_info=True)
        return None, None, False, f"erro ao interpretar o XML: {erro}", []

    chave_registro = chave_do_registro(info)
    log.info(
        "%s | registro=%s produtos=%d status=%s revisao=%s",
        rel, chave_registro, len(info.get("produtos") or []),
        info.get("status_extracao"), info.get("revisao_manual"))
    return (info, chave_registro, bool(info.get("chave_valida")),
            info.get("motivo_extracao_parcial"), [])


def montar_documento_xml(notas, pasta_raiz=None, falhas=None) -> dict:
    """Payload do JSON EXCLUSIVO de XML (``notas_fiscais_xml.json``)."""
    return {
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "pasta_raiz": str(pasta_raiz) if pasta_raiz is not None else None,
        "fonte": "XML da NF-e",
        "quantidade_notas": len(notas or {}),
        "falhas": list(falhas or []),
        "notas": notas or {},
    }


def salvar_json_xml(notas, caminho, pasta_raiz=None, falhas=None) -> Path:
    """Grava o JSON exclusivo de XML."""
    caminho = Path(caminho)
    salvar_json(montar_documento_xml(notas, pasta_raiz, falhas), caminho)
    return caminho


# ---------------------------------------------------------------------------
# Linha de comando
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Extrai notas fiscais de arquivos XML de NF-e.")
    parser.add_argument("--raiz", default=None,
                        help="Pasta com os XMLs (padrao: pasta do projeto).")
    parser.add_argument("--json", dest="json_path",
                        default=NOME_ARQUIVO_XML_JSON,
                        help="JSON de saida (padrao: notas_fiscais_xml.json).")
    parser.add_argument("--log", dest="log_path", default=None,
                        help="Arquivo de log de rastreio.")
    args = parser.parse_args(argv)

    configurar_log(args.log_path)
    log.info("==== INICIO DA EXTRACAO XML->JSON ====")

    raiz = (Path(args.raiz).resolve() if args.raiz
            else Path(__file__).resolve().parent.parent)
    json_path = Path(args.json_path)
    if not json_path.is_absolute():
        json_path = raiz / json_path

    xmls = sorted(raiz.rglob("*.xml"))
    print("=" * 78)
    print(" EXTRACAO DE NOTAS FISCAIS (XML -> JSON)")
    print(f" Raiz: {raiz}")
    print(f" JSON: {json_path}")
    print(f" XMLs encontrados: {len(xmls)}")
    print("=" * 78)

    notas, falhas = {}, []
    for indice, caminho in enumerate(xmls, 1):
        rel = str(caminho.relative_to(raiz))
        print(f"[{indice}/{len(xmls)}] Processando: {rel}")
        info, chave, ok, motivo, _ = processar_xml(caminho, raiz)
        if not info:
            falhas.append({"arquivo": rel, "motivo": motivo})
            print(f"    >> NAO processado -> {motivo}")
            continue
        notas[chave] = info
        print(f"    >> Registro: {chave} | produtos: "
              f"{len(info.get('produtos') or [])} | status: "
              f"{info.get('status_extracao')}")

    salvar_json_xml(notas, json_path, raiz, falhas)
    print("-" * 78)
    print(f" Notas no JSON : {len(notas)}")
    print(f" Falhas        : {len(falhas)}")
    print(f" Arquivo       : {json_path}")
    return 0 if notas else 1


if __name__ == "__main__":
    raise SystemExit(main())

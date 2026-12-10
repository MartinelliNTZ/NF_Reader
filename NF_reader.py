# -*- coding: utf-8 -*-
"""
Leitor de Notas Fiscais - arquivo principal/orquestrador.

Responsabilidade deste módulo:
    - iniciar a aplicação;
    - conectar a UI ao processamento;
    - validar pasta e configurações;
    - coordenar QThread;
    - chamar o pipeline existente em `core/`;
    - consolidar resultados;
    - entregar os dados prontos para a UI exibir.

Fontes de dados aceitas na pasta (e subpastas):
    - PDF de NF-e/DANFE  -> `core/extrair_notas.py` (texto nativo/OCR);
    - XML de NF-e        -> `core/extrair_xml.py` (dados oficiais).

Artefatos gerados na pasta:
    - notas_fiscais.json       registros consolidados (PDF + XML);
    - notas_fiscais.csv        uma linha por produto;
    - notas_fiscais_xml.json   somente notas lidas de XML (com a árvore XML);
    - ocr_textos.json          texto/itens/qualidade do OCR por arquivo;
    - relatorio_normalizacao.txt  valores numéricos em revisão manual.

A interface visual está em:
    core/ui_principal.py

Execução:
    python NF_reader.py
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication

# =============================================================================
# Configuração do projeto
# =============================================================================

DIRETORIO_BASE = Path(__file__).resolve().parent

if str(DIRETORIO_BASE) not in sys.path:
    sys.path.insert(0, str(DIRETORIO_BASE))


# =============================================================================
# Componentes do projeto
# =============================================================================

from core.ui_main import (
    JanelaPrincipal,
    aplicar_tema_global,
)

from core.Config import (
    CAMINHO_PREFERENCIAS,
    DIRETORIO_BASE as DIRETORIO_BASE_CONFIG,
)

from core.Preferencias import GerenciadorPreferencias

from core.extrair_notas import (
    carregar_json,
    generar_reporte as gerar_relatorio,
    hash_do_arquivo,
    ler_paginas_texto,
    obter_engine_ocr as obter_motor_ocr,
    processar_pdf,
    salvar_json,
)

from core.leitura_documento import (
    MAX_SIDE_LEN_PADRAO,
    TEXT_SCORE_PADRAO,
)

from core.extrair_xml import (
    NOME_ARQUIVO_XML_JSON,
    processar_xml as processar_arquivo_xml,
    salvar_json_xml,
)

from core.texto_ocr import (
    NOME_ARQUIVO_TEXTO_OCR,
    carregar_textos,
    montar_registro as montar_registro_texto,
    registrar_arquivo as registrar_texto_arquivo,
    salvar_textos,
)

from core.rastreio import (
    configurar_log,
    log as rastreio_log,
)

from core.generar_csv import (
    construir_filas as construir_linhas,
    guardar_csv as salvar_csv,
)


# A raiz usada pelo orquestrador e a raiz central da configuracao devem ser a
# mesma, evitando caminhos divergentes entre os modulos.
DIRETORIO_BASE = DIRETORIO_BASE_CONFIG


NOME_ARQUIVO_JSON = "notas_fiscais.json"
NOME_ARQUIVO_CSV = "notas_fiscais.csv"
NOME_ARQUIVO_RELATORIO = "relatorio_normalizacao.txt"


# =============================================================================
# Regras auxiliares de domínio
# =============================================================================

def valor_esta_vazio(valor) -> bool:
    """Retorna True quando um valor não contém informação útil."""
    if valor is None:
        return True

    if isinstance(valor, str):
        return valor.strip() == ""

    if isinstance(valor, (list, dict)):
        return len(valor) == 0

    return False


def mesclar_listas(
    nova_lista,
    lista_existente,
):
    """Mescla listas preservando valores existentes."""
    resultado = list(lista_existente)

    for indice, novo_valor in enumerate(nova_lista):
        if indice < len(resultado):
            valor_existente = resultado[indice]

            if isinstance(novo_valor, dict) and isinstance(valor_existente, dict):
                resultado[indice] = mesclar_dados(
                    novo_valor,
                    valor_existente,
                )

            elif valor_esta_vazio(valor_existente) and not valor_esta_vazio(novo_valor):
                resultado[indice] = novo_valor

        else:
            resultado.append(novo_valor)

    return resultado


def mesclar_dados(
    novos_dados,
    dados_existentes,
):
    """
    Mescla os novos dados sem sobrescrever valores já preenchidos.
    """
    if not isinstance(dados_existentes, dict):
        if valor_esta_vazio(dados_existentes):
            if isinstance(novos_dados, dict):
                return dict(novos_dados)

            return novos_dados

        return dados_existentes

    if not isinstance(novos_dados, dict):
        return dados_existentes

    resultado = dict(dados_existentes)

    for chave, novo_valor in novos_dados.items():
        if chave not in resultado:
            resultado[chave] = novo_valor
            continue

        valor_existente = resultado[chave]

        if isinstance(novo_valor, dict) and isinstance(valor_existente, dict):
            resultado[chave] = mesclar_dados(
                novo_valor,
                valor_existente,
            )

        elif isinstance(novo_valor, list) and isinstance(valor_existente, list):
            resultado[chave] = mesclar_listas(
                novo_valor,
                valor_existente,
            )

        elif valor_esta_vazio(valor_existente) and not valor_esta_vazio(novo_valor):
            resultado[chave] = novo_valor

    return resultado


def mesclar_com_xml(
    dados_xml,
    dados_existentes,
):
    """Mescla o registro do XML sobre o registro vindo do PDF.

    O XML é a fonte OFICIAL da NF-e: seus valores prevalecem. Campos que só
    existem no PDF (ex.: ``texto_ocr``) são preservados, e a estrutura é mantida
    (nenhuma chave do PDF é descartada).
    """
    if not isinstance(dados_existentes, dict):
        return dict(dados_xml) if isinstance(dados_xml, dict) else dados_xml
    if not isinstance(dados_xml, dict):
        return dados_existentes

    resultado = dict(dados_existentes)
    for chave, valor in dados_xml.items():
        if chave == "texto_ocr":
            # o texto pertence à leitura do PDF, não ao XML
            continue
        existente = resultado.get(chave)
        if isinstance(valor, dict) and isinstance(existente, dict):
            resultado[chave] = mesclar_com_xml(valor, existente)
        elif not valor_esta_vazio(valor):
            resultado[chave] = valor
    return resultado


# =============================================================================
# Utilitários do orquestrador
# =============================================================================

def formatar_tamanho_arquivo(
    caminho: Path,
) -> str:
    if not caminho.exists():
        return "—"

    tamanho = caminho.stat().st_size

    if tamanho < 1024:
        return f"{tamanho} B"

    if tamanho < 1024 * 1024:
        return f"{tamanho / 1024:.0f} kB"

    return f"{tamanho / (1024 * 1024):.1f} MB"


def _normalizar_referencia_arquivo(valor) -> str:
    """Normaliza caminhos relativos armazenados nos artefatos."""
    return str(valor or "").replace("\\", "/").lstrip("./").casefold()


def _registros_de_arquivos(dados) -> list[dict]:
    """Retorna os registros fiscais que podem identificar um arquivo."""
    if not isinstance(dados, dict):
        return []

    return [registro for registro in dados.values()
            if isinstance(registro, dict)]


def _arquivo_ja_processado(
    caminho: Path,
    pasta_raiz: Path,
    registros: list[dict],
) -> bool:
    """Confere caminho/hash antes de reprocessar um documento.

    O caminho relativo evita repetir o mesmo documento na mesma pasta. O hash
    permite detectar quando um arquivo foi substituido mantendo o mesmo nome.
    """
    try:
        caminho_relativo = caminho.relative_to(pasta_raiz)
    except ValueError:
        caminho_relativo = caminho.name

    referencia = _normalizar_referencia_arquivo(str(caminho_relativo))
    hash_atual = None

    try:
        hash_atual = hash_do_arquivo(caminho)
    except Exception:  # noqa: BLE001
        hash_atual = None

    for registro in registros:
        referencia_existente = _normalizar_referencia_arquivo(
            registro.get("caminho_relativo") or registro.get("arquivo")
        )
        hash_existente = str(registro.get("hash_arquivo") or "")

        if hash_atual and hash_existente and hash_atual == hash_existente:
            return True

        if referencia_existente == referencia:
            # Registros antigos podem nao conter hash. Nesse caso o caminho
            # continua sendo a melhor identificacao disponivel.
            return not hash_existente or not hash_atual or hash_existente == hash_atual

    return False


def _carregar_notas_xml_existentes(caminho: Path) -> tuple[dict, list[dict]]:
    """Carrega notas/falhas do JSON exclusivo de XML, se existir."""
    dados = carregar_json(caminho)
    if not isinstance(dados, dict):
        return {}, []

    notas = dados.get("notas")
    falhas = dados.get("falhas")
    return (
        dict(notas) if isinstance(notas, dict) else {},
        list(falhas) if isinstance(falhas, list) else [],
    )


def abrir_caminho(
    caminho: Path,
) -> None:
    """Abre arquivo/pasta no aplicativo padrão do sistema operacional."""
    caminho = caminho.resolve()

    if not caminho.exists():
        raise FileNotFoundError(
            f"O caminho não existe: {caminho}"
        )

    if sys.platform.startswith("win"):
        os.startfile(str(caminho))

    elif sys.platform == "darwin":
        subprocess.Popen(
            ["open", str(caminho)]
        )

    else:
        subprocess.Popen(
            ["xdg-open", str(caminho)]
        )


# =============================================================================
# Processamento
# =============================================================================

CallbackProgresso = Optional[
    Callable[[int, str], None]
]
CallbackStatus = Optional[
    Callable[[str], None]
]
CallbackAviso = Optional[
    Callable[[str], None]
]


def processar_pasta(
    pasta_raiz,
    usar_ocr=True,
    incluir_texto_ocr_csv=False,
    dpi=300,
    apenas_adicionar=True,
    campos_csv=None,
    processar_xml=True,
    gerar_texto_ocr_json=True,
    incluir_texto_ocr_json=False,
    forcar_ocr=False,
    ocr_max_side_len=MAX_SIDE_LEN_PADRAO,
    ocr_text_score=TEXT_SCORE_PADRAO,
    processar_somente_faltantes=False,
    callback_progresso: CallbackProgresso = None,
    callback_status: CallbackStatus = None,
    callback_aviso: CallbackAviso = None,
) -> dict:
    """
    Executa o pipeline de processamento.

    Esta função não conhece a interface gráfica. Ela recebe callbacks genéricos
    que o worker converte em sinais Qt.

    Saídas geradas na pasta:
        notas_fiscais.json       - registros consolidados (PDF + XML);
        notas_fiscais.csv        - uma linha por produto;
        notas_fiscais_xml.json   - SOMENTE notas lidas de XML (com a árvore
                                   completa do XML em ``notas[chave].xml``);
        ocr_textos.json          - texto/itens/qualidade do OCR por arquivo;
        relatorio_normalizacao.txt - valores numéricos em revisão.
    """
    pasta_raiz = Path(
        pasta_raiz
    ).resolve()

    caminho_json = (
        pasta_raiz / NOME_ARQUIVO_JSON
    )
    caminho_csv = (
        pasta_raiz / NOME_ARQUIVO_CSV
    )
    caminho_relatorio = (
        pasta_raiz / NOME_ARQUIVO_RELATORIO
    )
    caminho_xml_json = (
        pasta_raiz / NOME_ARQUIVO_XML_JSON
    )
    caminho_texto_ocr = (
        pasta_raiz / NOME_ARQUIVO_TEXTO_OCR
    )

    arquivos_pdf = sorted(
        pasta_raiz.rglob("*.pdf")
    )
    arquivos_xml = (
        sorted(pasta_raiz.rglob("*.xml"))
        if processar_xml else []
    )

    quantidade_pdfs_encontrados = len(arquivos_pdf)
    quantidade_xml_encontrados = len(arquivos_xml)

    rastreio_log.info("==== PIPELINE NF_reader | pasta=%s", pasta_raiz)
    rastreio_log.info(
        "pipeline | PDFs=%d XMLs=%d OCR=%s forcar_ocr=%s dpi=%d "
        "max_side_len=%d text_score=%.2f incluir_ocr_csv=%s "
        "apenas_adicionar=%s somente_faltantes=%s",
        len(arquivos_pdf), len(arquivos_xml), usar_ocr, forcar_ocr, dpi,
        ocr_max_side_len, ocr_text_score, incluir_texto_ocr_csv,
        apenas_adicionar, processar_somente_faltantes)
    rastreio_log.info("pipeline | filtro de campos (%s): %s",
                      "todos" if campos_csv is None else len(campos_csv),
                      "todos" if campos_csv is None else list(campos_csv))

    if not arquivos_pdf and not arquivos_xml:
        rastreio_log.warning(
            "pipeline | nenhum PDF/XML encontrado em %s", pasta_raiz)
        return {
            "erro": (
                "Nenhum arquivo PDF ou XML foi encontrado "
                "na pasta informada."
            )
        }

    if callback_status:
        callback_status(
            "Carregando dados existentes..."
        )

    dados = carregar_json(
        caminho_json
    )

    if not isinstance(dados, dict):
        dados = {}

    quantidade_antes = len(dados)
    rastreio_log.info("pipeline | JSON existente: %s (chaves=%d)",
                      caminho_json, quantidade_antes)

    registros_existentes = _registros_de_arquivos(dados)
    pdfs_ignorados = 0
    xmls_ignorados = 0

    if processar_somente_faltantes:
        arquivos_pdf_novos = [
            caminho for caminho in arquivos_pdf
            if not _arquivo_ja_processado(
                caminho, pasta_raiz, registros_existentes
            )
        ]
        arquivos_xml_novos = [
            caminho for caminho in arquivos_xml
            if not _arquivo_ja_processado(
                caminho, pasta_raiz, registros_existentes
            )
        ]

        pdfs_ignorados = len(arquivos_pdf) - len(arquivos_pdf_novos)
        xmls_ignorados = len(arquivos_xml) - len(arquivos_xml_novos)
        arquivos_pdf = arquivos_pdf_novos
        arquivos_xml = arquivos_xml_novos

        rastreio_log.info(
            "pipeline | somente faltantes: PDFs novos=%d ignorados=%d; "
            "XMLs novos=%d ignorados=%d",
            len(arquivos_pdf), pdfs_ignorados,
            len(arquivos_xml), xmls_ignorados,
        )

    # -------------------------------------------------------------------------
    # Texto do OCR (arquivo externo, acumulativo)
    # -------------------------------------------------------------------------

    textos_ocr = carregar_textos(caminho_texto_ocr)
    textos_ocr["pasta_raiz"] = str(pasta_raiz)
    textos_ocr["configuracao"] = {
        "dpi": dpi,
        "max_side_len": int(ocr_max_side_len),
        "text_score": float(ocr_text_score),
        "forcar_ocr": bool(forcar_ocr),
        "usar_ocr": bool(usar_ocr),
    }
    quantidade_textos_antes = len(textos_ocr.get("arquivos") or {})
    rastreio_log.info(
        "pipeline | texto OCR externo: %s (%d arquivos)",
        caminho_texto_ocr, quantidade_textos_antes)

    # -------------------------------------------------------------------------
    # OCR
    # -------------------------------------------------------------------------

    motor_ocr = None

    if usar_ocr and arquivos_pdf:
        if callback_status:
            callback_status(
                "Inicializando o mecanismo de OCR (RapidOCR)..."
            )

        try:
            motor_ocr = obter_motor_ocr(
                max_side_len=ocr_max_side_len,
                text_score=ocr_text_score,
            )
            rastreio_log.info(
                "pipeline | motor OCR inicializado (max_side_len=%d, "
                "text_score=%.2f)", ocr_max_side_len, ocr_text_score)

            if callback_status:
                callback_status(
                    "Mecanismo de OCR inicializado."
                )

        except Exception as erro:  # noqa: BLE001
            motor_ocr = None
            rastreio_log.error("pipeline | falha ao iniciar RapidOCR: %s", erro)

            mensagem = (
                f"Não foi possível iniciar o RapidOCR: {erro}. "
                "PDFs sem texto incorporado não poderão ser processados."
            )

            if callback_aviso:
                callback_aviso(mensagem)

    quantidade_total_pdfs = len(arquivos_pdf)
    quantidade_total_xml = len(arquivos_xml)
    quantidade_total_documentos = (
        quantidade_total_pdfs + quantidade_total_xml
    )

    horario_inicio = time.time()

    contadores = {
        "inseridas": 0,
        "atualizadas": 0,
        "parciais": 0,
        "falhas": 0,
    }

    detalhes_falhas = []
    registros_para_revisao = []

    # -------------------------------------------------------------------------
    # PDFs
    # -------------------------------------------------------------------------

    for indice, caminho_pdf in enumerate(
        arquivos_pdf,
        start=1,
    ):
        caminho_relativo = caminho_pdf.relative_to(
            pasta_raiz
        )

        percentual = int(
            ((indice - 1) / quantidade_total_documentos) * 90
        )

        texto_progresso = (
            f"[{indice}/{quantidade_total_documentos}] "
            f"Processando {caminho_pdf.name}"
        )

        rastreio_log.info("pipeline | [%d/%d] processando %s",
                          indice, quantidade_total_documentos,
                          caminho_relativo)

        if callback_progresso:
            callback_progresso(
                percentual,
                texto_progresso,
            )

        if callback_status:
            callback_status(
                texto_progresso
            )

        # PDF sem OCR disponível
        if motor_ocr is None:
            try:
                possui_texto = (
                    ler_paginas_texto(
                        caminho_pdf
                    )
                    is not None
                )

            except Exception:  # noqa: BLE001
                possui_texto = False

            if not possui_texto:
                contadores["falhas"] += 1
                rastreio_log.warning(
                    "pipeline | %s | PDF sem texto incorporado e sem OCR", 
                    caminho_relativo)
                detalhes_falhas.append(
                    {
                        "arquivo": str(
                            caminho_relativo
                        ),
                        "motivo": (
                            "PDF sem texto incorporado e "
                            "mecanismo de OCR indisponível."
                        ),
                    }
                )

                continue

        # Extração
        coletor_texto: dict = {}

        try:
            (
                informacoes_nota,
                chave_acesso,
                extracao_completa,
                motivo,
                revisao,
            ) = processar_pdf(
                caminho_pdf,
                pasta_raiz,
                motor_ocr,
                dpi,
                coletor_texto=coletor_texto,
                incluir_texto_ocr=incluir_texto_ocr_json,
                forcar_ocr=forcar_ocr,
            )

        except Exception as erro:  # noqa: BLE001
            informacoes_nota = None
            chave_acesso = None
            extracao_completa = None
            motivo = (
                f"Erro inesperado: {erro}"
            )
            revisao = []

            traceback.print_exc()
            rastreio_log.error(
                "pipeline | %s | erro inesperado: %s",
                caminho_relativo, erro,
                exc_info=True)

        # ---- texto lido, sempre registrado no JSON externo ------------------
        if gerar_texto_ocr_json:
            registro_texto = montar_registro_texto(
                str(caminho_relativo),
                coletor_texto.get("itens") or [],
                origem=coletor_texto.get("origem"),
                dpi=dpi,
                diagnostico=coletor_texto.get("diagnostico"),
                hash_arquivo=(informacoes_nota or {}).get("hash_arquivo"),
            )
            registrar_texto_arquivo(
                textos_ocr,
                str(caminho_relativo),
                registro_texto,
            )
            rastreio_log.info(
                "pipeline | %s | texto externo: origem=%s itens=%d "
                "confianca_media=%s", caminho_relativo,
                registro_texto.get("origem_texto"),
                registro_texto.get("quantidade_itens"),
                registro_texto.get("confianca_media"))

        if not chave_acesso:
            contadores["falhas"] += 1
            rastreio_log.error(
                "pipeline | %s | NAO processado -> %s",
                caminho_relativo, motivo)

            detalhes_falhas.append(
                {
                    "arquivo": str(
                        caminho_relativo
                    ),
                    "motivo": motivo,
                }
            )

            continue

        registros_para_revisao.extend(
            revisao
        )

        # Consolidação
        if chave_acesso in dados:
            if apenas_adicionar:
                dados[chave_acesso] = mesclar_dados(
                    informacoes_nota,
                    dados[chave_acesso],
                )
            else:
                dados[chave_acesso] = (
                    informacoes_nota
                )

            contadores["atualizadas"] += 1
            rastreio_log.info("pipeline | %s | chave %s ATUALIZADA",
                              caminho_relativo, chave_acesso)

        else:
            dados[chave_acesso] = (
                informacoes_nota
            )
            contadores["inseridas"] += 1
            rastreio_log.info("pipeline | %s | chave %s INSERTADA",
                              caminho_relativo, chave_acesso)

        if not extracao_completa:
            contadores["parciais"] += 1
            rastreio_log.warning("pipeline | %s | extracao PARCIAL (%s)",
                                 caminho_relativo,
                                 informacoes_nota.get("motivo_extracao_parcial")
                                 if informacoes_nota else motivo)

    # -------------------------------------------------------------------------
    # XML (fonte oficial da NF-e, sem OCR)
    # -------------------------------------------------------------------------

    # falhas de PDF (as falhas totais passam a incluir tambem os XMLs)
    falhas_pdf = contadores["falhas"]

    notas_xml, falhas_xml = _carregar_notas_xml_existentes(
        caminho_xml_json
    )
    xml_processados = 0

    for indice, caminho_xml in enumerate(arquivos_xml, start=1):
        caminho_relativo = caminho_xml.relative_to(
            pasta_raiz
        )

        posicao = quantidade_total_pdfs + indice
        percentual = int(
            ((posicao - 1) / quantidade_total_documentos) * 90
        )

        texto_progresso = (
            f"[{posicao}/{quantidade_total_documentos}] "
            f"Processando {caminho_xml.name}"
        )

        rastreio_log.info("pipeline | [%d/%d] processando XML %s",
                          posicao, quantidade_total_documentos,
                          caminho_relativo)

        if callback_progresso:
            callback_progresso(percentual, texto_progresso)
        if callback_status:
            callback_status(texto_progresso)

        try:
            (
                informacoes_xml,
                chave_xml,
                extracao_completa,
                motivo,
                revisao,
            ) = processar_arquivo_xml(
                caminho_xml,
                pasta_raiz,
            )

        except Exception as erro:  # noqa: BLE001
            informacoes_xml = None
            chave_xml = None
            extracao_completa = None
            motivo = f"Erro inesperado: {erro}"
            revisao = []

            traceback.print_exc()
            rastreio_log.error(
                "pipeline | %s | erro inesperado no XML: %s",
                caminho_relativo, erro, exc_info=True)

        if not informacoes_xml or not chave_xml:
            contadores["falhas"] += 1
            rastreio_log.error(
                "pipeline | %s | XML NAO processado -> %s",
                caminho_relativo, motivo)

            detalhe = {
                "arquivo": str(caminho_relativo),
                "motivo": motivo or "XML nao processado",
            }
            detalhes_falhas.append(detalhe)
            falhas_xml.append(detalhe)
            continue

        xml_processados += 1
        registros_para_revisao.extend(revisao or [])
        notas_xml[chave_xml] = informacoes_xml

        if chave_xml in dados:
            # o XML prevalece sobre o que foi lido por OCR no PDF
            dados[chave_xml] = mesclar_com_xml(
                informacoes_xml,
                dados[chave_xml],
            )
            contadores["atualizadas"] += 1
            rastreio_log.info(
                "pipeline | %s | chave %s ATUALIZADA (XML prevalece)",
                caminho_relativo, chave_xml)
        else:
            dados[chave_xml] = informacoes_xml
            contadores["inseridas"] += 1
            rastreio_log.info("pipeline | %s | chave %s INSERTADA (XML)",
                              caminho_relativo, chave_xml)

        if not extracao_completa:
            contadores["parciais"] += 1
            rastreio_log.warning(
                "pipeline | %s | extracao XML PARCIAL (%s)",
                caminho_relativo,
                informacoes_xml.get("motivo_extracao_parcial"))

    # -------------------------------------------------------------------------
    # Saídas
    # -------------------------------------------------------------------------

    if callback_progresso:
        callback_progresso(
            92,
            "Salvando JSON...",
        )

    salvar_json(
        dados,
        caminho_json,
    )

    if arquivos_xml:
        if callback_progresso:
            callback_progresso(
                93,
                "Salvando JSON de XML...",
            )

        salvar_json_xml(
            notas_xml,
            caminho_xml_json,
            pasta_raiz,
            falhas_xml,
        )
        rastreio_log.info(
            "pipeline | JSON de XML: %s (%d notas, %d falhas)",
            caminho_xml_json, len(notas_xml), len(falhas_xml))

    if gerar_texto_ocr_json and arquivos_pdf:
        if callback_progresso:
            callback_progresso(
                94,
                "Salvando JSON do texto OCR...",
            )

        salvar_textos(textos_ocr, caminho_texto_ocr)
        rastreio_log.info(
            "pipeline | JSON de texto OCR: %s (%d arquivos)",
            caminho_texto_ocr, len(textos_ocr.get("arquivos") or {}))

    quantidade_depois = len(
        dados
    )

    if callback_progresso:
        callback_progresso(
            95,
            "Gerando CSV...",
        )

    cabecalhos, linhas = construir_linhas(
        dados,
        incluir_ocr=incluir_texto_ocr_csv,
        colunas=campos_csv,
        textos_ocr=textos_ocr if incluir_texto_ocr_csv else None,
    )

    salvar_csv(
        caminho_csv,
        cabecalhos,
        linhas,
    )

    quantidade_anomalias = None

    if registros_para_revisao:
        if callback_progresso:
            callback_progresso(
                98,
                "Gerando relatório de normalização...",
            )

        quantidade_anomalias = gerar_relatorio(
            registros_para_revisao,
            caminho_relatorio,
        )

    duracao_segundos = (
        time.time() - horario_inicio
    )

    rastreio_log.info(
        "pipeline | RESULTADO: pdfs=%d xmls=%d xml_ok=%d inseridas=%d "
        "atualizadas=%d parciais=%d falhas=%d antes=%d depois=%d duracao=%.1fs",
        quantidade_total_pdfs, quantidade_total_xml, xml_processados,
        contadores["inseridas"], contadores["atualizadas"],
        contadores["parciais"], contadores["falhas"], quantidade_antes,
        quantidade_depois, duracao_segundos)
    if detalhes_falhas:
        for d in detalhes_falhas:
            rastreio_log.error("pipeline | FALHA %s -> %s",
                               d.get("arquivo"), d.get("motivo"))
    rastreio_log.info("pipeline | JSON=%s CSV=%s", caminho_json, caminho_csv)
    rastreio_log.info("pipeline | XML JSON=%s | TEXTO OCR JSON=%s",
                      caminho_xml_json, caminho_texto_ocr)

    if callback_progresso:
        callback_progresso(
            100,
            "Processamento concluído.",
        )

    if callback_status:
        callback_status(
            "Processamento concluído."
        )

    return {
        "pasta_raiz": str(pasta_raiz),
        "caminho_json": str(caminho_json),
        "caminho_csv": str(caminho_csv),
        "caminho_relatorio": str(
            caminho_relatorio
        ),
        "caminho_xml_json": str(caminho_xml_json),
        "caminho_texto_ocr": str(caminho_texto_ocr),
        "quantidade_pdfs": quantidade_pdfs_encontrados,
        "pdfs_processados": quantidade_total_pdfs,
        "pdfs_ignorados": pdfs_ignorados,
        "quantidade_xml": quantidade_xml_encontrados,
        "xmls_processados": quantidade_total_xml,
        "xmls_ignorados": xmls_ignorados,
        "xml_processados": xml_processados,
        "xml_falhas": len(falhas_xml),
        "falhas_pdf": falhas_pdf,
        "quantidade_textos_ocr": len(
            textos_ocr.get("arquivos") or {}
        ),
        "inseridas": contadores["inseridas"],
        "atualizadas": (
            contadores["atualizadas"]
        ),
        "parciais": contadores["parciais"],
        "falhas": contadores["falhas"],
        "detalhes_falhas": detalhes_falhas,
        "quantidade_antes": (
            quantidade_antes
        ),
        "quantidade_depois": (
            quantidade_depois
        ),
        "linhas_csv": len(linhas),
        "colunas_csv": len(cabecalhos),
        "anomalias": quantidade_anomalias,
        "duracao_segundos": duracao_segundos,
    }


# =============================================================================
# Worker
# =============================================================================

class TrabalhadorProcessamento(QObject):
    """
    Adaptador entre o processamento e QThread.

    Sua função é executar `processar_pasta` fora da thread da interface.
    """

    progresso = Signal(int, str)
    status = Signal(str)
    aviso = Signal(str)
    concluido = Signal(dict)
    erro = Signal(str)

    def __init__(
        self,
        configuracao: dict,
    ):
        super().__init__()

        self.configuracao = dict(
            configuracao
        )

    @Slot()
    def executar(self) -> None:
        try:
            resultado = processar_pasta(
                pasta_raiz=(
                    self.configuracao["pasta"]
                ),
                usar_ocr=(
                    self.configuracao["usar_ocr"]
                ),
                incluir_texto_ocr_csv=(
                    self.configuracao[
                        "incluir_texto_ocr_csv"
                    ]
                ),
                dpi=(
                    self.configuracao["dpi"]
                ),
                apenas_adicionar=(
                    self.configuracao[
                        "apenas_adicionar"
                    ]
                ),
                processar_somente_faltantes=(
                    self.configuracao.get(
                        "processar_somente_faltantes",
                        False,
                    )
                ),
                campos_csv=(
                    self.configuracao.get(
                        "campos_csv"
                    )
                ),
                processar_xml=(
                    self.configuracao.get(
                        "processar_xml",
                        True,
                    )
                ),
                gerar_texto_ocr_json=(
                    self.configuracao.get(
                        "gerar_texto_ocr_json",
                        True,
                    )
                ),
                incluir_texto_ocr_json=(
                    self.configuracao.get(
                        "incluir_texto_ocr_json",
                        False,
                    )
                ),
                forcar_ocr=(
                    self.configuracao.get(
                        "forcar_ocr",
                        False,
                    )
                ),
                ocr_max_side_len=(
                    self.configuracao.get(
                        "ocr_max_side_len",
                        MAX_SIDE_LEN_PADRAO,
                    )
                ),
                ocr_text_score=(
                    self.configuracao.get(
                        "ocr_text_score",
                        TEXT_SCORE_PADRAO,
                    )
                ),
                callback_progresso=(
                    self.progresso.emit
                ),
                callback_status=(
                    self.status.emit
                ),
                callback_aviso=(
                    self.aviso.emit
                ),
            )

            self.concluido.emit(
                resultado
            )

        except Exception:  # noqa: BLE001
            self.erro.emit(
                traceback.format_exc()
            )


# =============================================================================
# Orquestrador principal
# =============================================================================

class AplicacaoNotasFiscais(QObject):
    """
    Classe principal da aplicação.

    Responsabilidades:
        - criar/conectar a view;
        - validar entradas;
        - consultar estado da pasta;
        - iniciar e encerrar worker/thread;
        - receber resultados;
        - transformar arquivos em dados de apresentação;
        - mandar a view atualizar a tela.
    """

    def __init__(self):
        super().__init__()

        self.gerenciador_preferencias = GerenciadorPreferencias(
            CAMINHO_PREFERENCIAS
        )
        preferencias = self.gerenciador_preferencias.carregar()

        self.janela = JanelaPrincipal(
            preferencias.get("pasta") or DIRETORIO_BASE,
            configuracao_inicial=preferencias,
        )

        self.thread_processamento: Optional[
            QThread
        ] = None

        self.trabalhador: Optional[
            TrabalhadorProcessamento
        ] = None

        self.ultimo_resultado: Optional[
            dict
        ] = None

        self._conectar_sinais()
        self.janela.configuracao_alterada.connect(
            self._salvar_preferencias
        )
        self._salvar_preferencias(
            self.janela.obter_configuracao()
        )
        self.atualizar_estado_pasta()

    # =========================================================================
    # Inicialização
    # =========================================================================

    def _conectar_sinais(self) -> None:
        self.janela.processamento_solicitado.connect(
            self.iniciar_processamento
        )

        self.janela.pasta_alterada.connect(
            self.atualizar_estado_pasta
        )

        self.janela.abrir_pasta_solicitado.connect(
            self.abrir_pasta_atual
        )

        self.janela.abrir_json_solicitado.connect(
            self.abrir_json
        )

        self.janela.abrir_csv_solicitado.connect(
            self.abrir_csv
        )

        self.janela.abrir_texto_ocr_solicitado.connect(
            self.abrir_texto_ocr
        )

        self.janela.abrir_xml_json_solicitado.connect(
            self.abrir_xml_json
        )

    def mostrar(self) -> None:
        self.janela.show()

    @Slot(dict)
    def _salvar_preferencias(self, configuracao: dict) -> None:
        """Persiste as opcoes atuais sem interromper a interface."""
        try:
            self.gerenciador_preferencias.salvar(configuracao)
        except OSError as erro:
            rastreio_log.warning(
                "preferences.json | nao foi possivel salvar: %s", erro
            )

    # =========================================================================
    # Estado da pasta
    # =========================================================================

    def _obter_pasta(
        self,
        mostrar_erro=False,
    ) -> Optional[Path]:
        configuracao = (
            self.janela.obter_configuracao()
        )

        caminho = configuracao["pasta"]

        if not caminho:
            if mostrar_erro:
                self.janela.mostrar_aviso(
                    "Pasta não informada",
                    (
                        "Selecione uma pasta "
                        "contendo arquivos PDF ou XML."
                    ),
                )

            return None

        pasta = Path(caminho)

        if not pasta.is_dir():
            if mostrar_erro:
                self.janela.mostrar_aviso(
                    "Pasta inválida",
                    (
                        "A pasta informada não existe:\n"
                        f"{pasta}"
                    ),
                )

            return None

        return pasta

    @Slot()
    @Slot(str)
    def atualizar_estado_pasta(
        self,
        _caminho="",
    ) -> None:
        pasta = self._obter_pasta(
            mostrar_erro=False
        )

        if pasta is None:
            self.janela.definir_estado_pasta(
                "—",
                "—",
                "—",
                "—",
                "—",
                "—",
            )
            return

        arquivos_pdf = list(
            pasta.rglob("*.pdf")
        )
        arquivos_xml = list(
            pasta.rglob("*.xml")
        )

        caminho_json = (
            pasta / NOME_ARQUIVO_JSON
        )
        caminho_csv = (
            pasta / NOME_ARQUIVO_CSV
        )
        caminho_texto_ocr = (
            pasta / NOME_ARQUIVO_TEXTO_OCR
        )

        quantidade_chaves = 0

        if caminho_json.exists():
            try:
                dados = carregar_json(
                    caminho_json
                )

                if isinstance(dados, dict):
                    quantidade_chaves = len(
                        dados
                    )

            except Exception:  # noqa: BLE001
                quantidade_chaves = 0

        self.janela.definir_estado_pasta(
            quantidade_pdfs=len(arquivos_pdf),
            tamanho_json=formatar_tamanho_arquivo(
                caminho_json
            ),
            tamanho_csv=formatar_tamanho_arquivo(
                caminho_csv
            ),
            quantidade_chaves=quantidade_chaves,
            quantidade_xml=len(arquivos_xml),
            tamanho_texto_ocr=formatar_tamanho_arquivo(
                caminho_texto_ocr
            ),
        )

    # =========================================================================
    # Execução
    # =========================================================================

    @Slot()
    def iniciar_processamento(self) -> None:
        if self.thread_processamento is not None:
            self.janela.mostrar_informacao(
                "Processamento em andamento",
                (
                    "Já existe um processamento "
                    "em execução."
                ),
            )
            return

        configuracao = (
            self.janela.obter_configuracao()
        )
        self._salvar_preferencias(configuracao)

        pasta = self._obter_pasta(
            mostrar_erro=True
        )

        if pasta is None:
            return

        arquivos_pdf = list(
            pasta.rglob("*.pdf")
        )
        arquivos_xml = (
            list(pasta.rglob("*.xml"))
            if configuracao.get("processar_xml", True) else []
        )

        if not arquivos_pdf and not arquivos_xml:
            self.janela.mostrar_aviso(
                "Nenhum documento encontrado",
                (
                    "A pasta selecionada não "
                    "contém arquivos PDF nem XML."
                ),
            )
            return

        configuracao["pasta"] = str(
            pasta
        )

        if not configuracao.get("campos_csv"):
            self.janela.mostrar_aviso(
                "Nenhum campo selecionado",
                (
                    "Marque ao menos um campo no grid "
                    "\"Campos do CSV\" para gerar o CSV."
                ),
            )
            return

        self.ultimo_resultado = None

        self.janela.limpar_resultados()
        self.janela.definir_processando(True)
        self.janela.atualizar_progresso(
            0,
            "Preparando processamento...",
        )
        self.janela.atualizar_status(
            "Processando..."
        )

        self.thread_processamento = QThread()
        self.trabalhador = (
            TrabalhadorProcessamento(
                configuracao
            )
        )

        self.trabalhador.moveToThread(
            self.thread_processamento
        )

        self.thread_processamento.started.connect(
            self.trabalhador.executar
        )

        self.trabalhador.progresso.connect(
            self.janela.atualizar_progresso
        )
        self.trabalhador.status.connect(
            self.janela.atualizar_status
        )
        self.trabalhador.aviso.connect(
            self._mostrar_aviso_worker
        )
        self.trabalhador.concluido.connect(
            self._processamento_concluido
        )
        self.trabalhador.erro.connect(
            self._processamento_com_erro
        )

        self.trabalhador.concluido.connect(
            self.thread_processamento.quit
        )
        self.trabalhador.erro.connect(
            self.thread_processamento.quit
        )

        self.thread_processamento.finished.connect(
            self.trabalhador.deleteLater
        )
        self.thread_processamento.finished.connect(
            self.thread_processamento.deleteLater
        )
        self.thread_processamento.finished.connect(
            self._thread_finalizada
        )

        self.thread_processamento.start()

    @Slot(str)
    def _mostrar_aviso_worker(
        self,
        mensagem: str,
    ) -> None:
        self.janela.mostrar_aviso(
            "Aviso",
            mensagem,
        )

    @Slot(dict)
    def _processamento_concluido(
        self,
        resultado: dict,
    ) -> None:
        if resultado.get("erro"):
            self.janela.atualizar_progresso(
                0,
                resultado["erro"],
            )
            self.janela.mostrar_aviso(
                "Processamento não realizado",
                resultado["erro"],
            )
            return

        self.ultimo_resultado = resultado

        self.janela.atualizar_progresso(
            100,
            (
                "Processamento concluído em "
                f"{resultado['duracao_segundos']:.1f} s."
            ),
        )

        self.janela.atualizar_status(
            "Processamento concluído."
        )

        # A UI recebe dados já preparados.
        self._enviar_resultado_para_ui(
            resultado
        )

        self.atualizar_estado_pasta()

        self.janela.mostrar_informacao(
            "Concluído",
            (
                "Processamento concluído com sucesso.\n\n"
                f"PDFs encontrados: "
                f"{resultado['quantidade_pdfs']}\n"
                f"PDFs processados: "
                f"{resultado.get('pdfs_processados', resultado['quantidade_pdfs'])}\n"
                f"PDFs ignorados por já existirem: "
                f"{resultado.get('pdfs_ignorados', 0)}\n"
                f"XMLs encontrados: "
                f"{resultado.get('quantidade_xml', 0)}\n"
                f"XMLs processados: "
                f"{resultado.get('xmls_processados', resultado.get('quantidade_xml', 0))}\n"
                f"XMLs ignorados por já existirem: "
                f"{resultado.get('xmls_ignorados', 0)}\n"
                f"Notas lidas de XML: "
                f"{resultado.get('xml_processados', 0)}\n"
                f"Novas chaves: "
                f"{resultado['inseridas']}\n"
                f"Já existentes: "
                f"{resultado['atualizadas']}\n"
                f"Extrações parciais: "
                f"{resultado['parciais']}\n"
                f"Falhas: "
                f"{resultado['falhas']}"
            ),
        )

    @Slot(str)
    def _processamento_com_erro(
        self,
        mensagem: str,
    ) -> None:
        self.janela.atualizar_progresso(
            0,
            (
                "O processamento foi "
                "interrompido por um erro."
            ),
        )

        self.janela.atualizar_status(
            "Erro durante o processamento."
        )

        self.janela.mostrar_erro(
            "Erro durante o processamento",
            mensagem,
        )

    @Slot()
    def _thread_finalizada(self) -> None:
        self.thread_processamento = None
        self.trabalhador = None

        self.janela.definir_processando(
            False
        )

    # =========================================================================
    # Preparação de dados para a UI
    # =========================================================================

    def _enviar_resultado_para_ui(
        self,
        resultado: dict,
    ) -> None:
        self.janela.exibir_metricas(
            pdfs=resultado["quantidade_pdfs"],
            novas=resultado["inseridas"],
            existentes=resultado["atualizadas"],
            parciais=resultado["parciais"],
            falhas=resultado["falhas"],
        )

        self.janela.exibir_resumo(
            self._montar_resumo(
                resultado
            )
        )

        texto_json = self._ler_json_formatado(
            Path(resultado["caminho_json"])
        )
        self.janela.exibir_json(
            texto_json
        )

        caminho_texto_ocr = Path(
            resultado.get(
                "caminho_texto_ocr",
                Path(resultado["pasta_raiz"]) / NOME_ARQUIVO_TEXTO_OCR,
            )
        )
        self.janela.exibir_texto_ocr(
            self._ler_texto_ocr_resumido(caminho_texto_ocr)
        )

        caminho_xml_json = Path(
            resultado.get(
                "caminho_xml_json",
                Path(resultado["pasta_raiz"]) / NOME_ARQUIVO_XML_JSON,
            )
        )
        self.janela.exibir_xml_json(
            self._ler_resumo_xml_json(caminho_xml_json)
        )

        cabecalhos, linhas = (
            self._ler_csv_para_tabela(
                Path(resultado["caminho_csv"])
            )
        )

        self.janela.exibir_csv(
            cabecalhos,
            linhas,
        )

        self.janela.exibir_falhas(
            resultado.get(
                "detalhes_falhas",
                [],
            )
        )

        self.janela.definir_arquivos_disponiveis(
            json_disponivel=Path(
                resultado["caminho_json"]
            ).exists(),
            csv_disponivel=Path(
                resultado["caminho_csv"]
            ).exists(),
            texto_ocr_disponivel=caminho_texto_ocr.exists(),
            xml_disponivel=caminho_xml_json.exists(),
        )

    def _montar_resumo(
        self,
        resultado: dict,
    ) -> str:
        linhas = [
            "RESUMO DO PROCESSAMENTO",
            "",
            f"Pasta: {resultado['pasta_raiz']}",
            "",
            (
                "PDFs encontrados: "
                f"{resultado['quantidade_pdfs']}"
            ),
            (
                "PDFs processados/ignorados: "
                f"{resultado.get('pdfs_processados', resultado['quantidade_pdfs'])}/"
                f"{resultado.get('pdfs_ignorados', 0)}"
            ),
            (
                "XMLs encontrados: "
                f"{resultado.get('quantidade_xml', 0)} "
                f"(lidos: {resultado.get('xml_processados', 0)}, "
                f"falhas: {resultado.get('xml_falhas', 0)})"
            ),
            (
                "XMLs processados/ignorados: "
                f"{resultado.get('xmls_processados', resultado.get('quantidade_xml', 0))}/"
                f"{resultado.get('xmls_ignorados', 0)}"
            ),
            (
                "PDFs com chave válida: "
                f"{resultado.get('pdfs_processados', resultado['quantidade_pdfs']) - resultado.get('falhas_pdf', resultado['falhas'])}"
            ),
            (
                "Novas chaves: "
                f"{resultado['inseridas']}"
            ),
            (
                "Chaves já existentes / mescladas: "
                f"{resultado['atualizadas']}"
            ),
            (
                "Extrações parciais: "
                f"{resultado['parciais']}"
            ),
            (
                "Falhas: "
                f"{resultado['falhas']}"
            ),
            "",
            (
                "Chaves no JSON: "
                f"{resultado['quantidade_antes']} -> "
                f"{resultado['quantidade_depois']}"
            ),
            (
                "CSV: "
                f"{resultado['linhas_csv']} linhas x "
                f"{resultado['colunas_csv']} colunas"
            ),
            (
                "Duração: "
                f"{resultado['duracao_segundos']:.1f} s"
            ),
            "",
            "ARQUIVOS",
            (
                "JSON: "
                f"{resultado['caminho_json']}"
            ),
            (
                "CSV: "
                f"{resultado['caminho_csv']}"
            ),
        ]

        caminho_xml_json = Path(
            resultado.get("caminho_xml_json", "")
        )
        if resultado.get("quantidade_xml") and caminho_xml_json.exists():
            linhas.append(
                "JSON de XML: "
                f"{resultado['caminho_xml_json']}"
            )

        caminho_texto_ocr = Path(
            resultado.get("caminho_texto_ocr", "")
        )
        if caminho_texto_ocr.exists():
            linhas.append(
                "JSON do texto OCR: "
                f"{resultado['caminho_texto_ocr']}"
            )

        caminho_relatorio = Path(
            resultado["caminho_relatorio"]
        )

        if caminho_relatorio.exists():
            linhas.append(
                "Relatório: "
                f"{resultado['caminho_relatorio']}"
            )

        if resultado["anomalias"] is not None:
            linhas.extend(
                [
                    "",
                    "REVISÃO",
                    (
                        "Valores numéricos que precisam "
                        "de revisão manual: "
                        f"{resultado['anomalias']}"
                    ),
                ]
            )

        return "\n".join(linhas)

    def _ler_json_formatado(
        self,
        caminho: Path,
    ) -> str:
        if not caminho.exists():
            return (
                "Arquivo JSON não encontrado."
            )

        try:
            with caminho.open(
                "r",
                encoding="utf-8",
            ) as arquivo:
                dados = json.load(
                    arquivo
                )

            return json.dumps(
                dados,
                ensure_ascii=False,
                indent=2,
            )

        except Exception as erro:  # noqa: BLE001
            return (
                "Não foi possível carregar "
                f"o JSON:\n{erro}"
            )

    def _ler_texto_ocr_resumido(
        self,
        caminho: Path,
        limite_por_arquivo: int = 4000,
    ) -> str:
        """Prévia legível de ``ocr_textos.json`` (o arquivo completo é grande).

        Mostra, por arquivo, os parâmetros de leitura, a qualidade e o texto
        (truncado). Os itens com bbox/confiança ficam disponíveis no arquivo
        completo, aberto pelo botão ao lado.
        """
        if not caminho.exists():
            return (
                "Nenhum JSON de texto OCR encontrado.\n"
                f"Esperado em: {caminho}"
            )

        try:
            with caminho.open("r", encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except Exception as erro:  # noqa: BLE001
            return f"Não foi possível carregar o JSON do OCR:\n{erro}"

        arquivos = dados.get("arquivos")
        if not isinstance(arquivos, dict):
            arquivos = {
                k: v for k, v in (dados or {}).items()
                if isinstance(v, dict)
            }

        configuracao = dados.get("configuracao") or {}
        linhas = [
            "TEXTO DO OCR POR ARQUIVO",
            "",
            f"Arquivo: {caminho}",
            (
                "Atualizado em: "
                f"{dados.get('atualizado_em') or dados.get('gerado_em')}"
            ),
            (
                "Configuração: "
                f"DPI={configuracao.get('dpi')} | "
                f"max_side_len={configuracao.get('max_side_len')} | "
                f"text_score={configuracao.get('text_score')} | "
                f"OCR={configuracao.get('usar_ocr')}"
            ),
            f"Arquivos registrados: {len(arquivos)}",
            "",
        ]

        if not arquivos:
            linhas.append("(nenhum texto registrado)")
            return "\n".join(linhas)

        for nome in sorted(arquivos):
            registro = arquivos.get(nome) or {}
            linhas.append("=" * 78)
            linhas.append(str(nome))
            linhas.append(
                "origem={origem} | paginas={paginas} | itens={itens} | "
                "confianca_media={media} | minima={minima} | "
                "baixa_confianca={baixa}".format(
                    origem=registro.get("origem_texto"),
                    paginas=registro.get("paginas"),
                    itens=registro.get("quantidade_itens"),
                    media=registro.get("confianca_media"),
                    minima=registro.get("confianca_minima"),
                    baixa=registro.get("itens_baixa_confianca"),
                )
            )

            texto = registro.get("texto") or ""
            if len(texto) > limite_por_arquivo:
                texto = (
                    texto[:limite_por_arquivo]
                    + "\n... (texto truncado nesta prévia; "
                      "abra o JSON completo ao lado)"
                )
            linhas.append(texto if texto else "(nenhum texto lido)")
            linhas.append("")

        return "\n".join(linhas)

    def _ler_resumo_xml_json(
        self,
        caminho: Path,
    ) -> str:
        """Prévia legível de ``notas_fiscais_xml.json`` (dados só de XML)."""
        if not caminho.exists():
            return (
                "Nenhum JSON de XML encontrado.\n"
                f"Esperado em: {caminho}"
            )

        try:
            with caminho.open("r", encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except Exception as erro:  # noqa: BLE001
            return f"Não foi possível carregar o JSON de XML:\n{erro}"

        notas = dados.get("notas") or {}
        falhas = dados.get("falhas") or []

        linhas = [
            "DADOS DE XML (fonte oficial da NF-e)",
            "",
            f"Arquivo: {caminho}",
            f"Gerado em: {dados.get('gerado_em')}",
            f"Notas: {len(notas)}",
            f"Falhas: {len(falhas)}",
            "",
        ]

        for chave in sorted(notas):
            nota = notas.get(chave) or {}
            emitente = nota.get("emitente") or {}
            destinatario = nota.get("destinatario") or {}
            linhas.append("=" * 78)
            linhas.append(f"Chave: {chave}")
            linhas.append(f"Arquivo: {nota.get('arquivo')}")
            linhas.append(
                "Número: {numero} | Série: {serie} | Emissão: {data} | "
                "Valor: {valor}".format(
                    numero=nota.get("numero_nota"),
                    serie=nota.get("serie"),
                    data=nota.get("data_emissao"),
                    valor=nota.get("valor_da_nota"),
                )
            )
            linhas.append(
                "Emitente: {nome} ({cnpj})".format(
                    nome=emitente.get("razao_social"),
                    cnpj=emitente.get("cnpj_cpf"),
                )
            )
            linhas.append(
                "Destinatário: {nome} ({cnpj})".format(
                    nome=destinatario.get("nome"),
                    cnpj=destinatario.get("cnpj_cpf"),
                )
            )
            linhas.append(
                "Peso bruto: {bruto} kg | Peso líquido: {liquido} kg | "
                "Volume: {volume} L".format(
                    bruto=nota.get("peso_bruto"),
                    liquido=nota.get("peso_liquido"),
                    volume=nota.get("volume_litros"),
                )
            )
            linhas.append(
                f"Status: {nota.get('status_extracao')} | "
                f"Revisão manual: {nota.get('revisao_manual')}"
            )

            produtos = nota.get("produtos") or []
            linhas.append(f"Produtos: {len(produtos)}")
            for indice, produto in enumerate(produtos, 1):
                linhas.append(
                    "  {indice}. {codigo} | {descricao} | "
                    "{quantidade} {unidade} | total {total}".format(
                        indice=indice,
                        codigo=produto.get("codigo"),
                        descricao=produto.get("descricao"),
                        quantidade=produto.get("quantidade"),
                        unidade=produto.get("unidade"),
                        total=produto.get("valor_total"),
                    )
                )

            for alerta in nota.get("alertas") or []:
                linhas.append(f"  ! {alerta}")
            linhas.append("")

        if falhas:
            linhas.append("FALHAS")
            for falha in falhas:
                linhas.append(
                    f"- {falha.get('arquivo')}: {falha.get('motivo')}"
                )

        return "\n".join(linhas)

    def _ler_csv_para_tabela(
        self,
        caminho: Path,
    ) -> tuple[list[str], list[list[str]]]:
        if not caminho.exists():
            return [], []

        try:
            with caminho.open(
                "r",
                encoding="utf-8-sig",
                newline="",
            ) as arquivo:
                leitor = csv.reader(
                    arquivo,
                    delimiter=";",
                )

                conteudo = list(
                    leitor
                )

        except Exception as erro:  # noqa: BLE001
            self.janela.mostrar_aviso(
                "Erro ao carregar CSV",
                str(erro),
            )
            return [], []

        if not conteudo:
            return [], []

        return (
            list(conteudo[0]),
            [
                list(linha)
                for linha in conteudo[1:]
            ],
        )

    # =========================================================================
    # Abertura de arquivos
    # =========================================================================

    @Slot()
    def abrir_pasta_atual(self) -> None:
        pasta = self._obter_pasta(
            mostrar_erro=True
        )

        if pasta is None:
            return

        try:
            abrir_caminho(
                pasta
            )

        except Exception as erro:  # noqa: BLE001
            self.janela.mostrar_erro(
                "Erro",
                (
                    "Não foi possível abrir "
                    f"a pasta:\n{erro}"
                ),
            )

    @Slot()
    def abrir_json(self) -> None:
        if not self.ultimo_resultado:
            return

        self._abrir_arquivo_resultado(
            "caminho_json",
            "JSON",
        )

    @Slot()
    def abrir_csv(self) -> None:
        if not self.ultimo_resultado:
            return

        self._abrir_arquivo_resultado(
            "caminho_csv",
            "CSV",
        )

    @Slot()
    def abrir_texto_ocr(self) -> None:
        if not self.ultimo_resultado:
            return

        caminho = Path(
            self.ultimo_resultado.get(
                "caminho_texto_ocr",
                Path(self.ultimo_resultado["pasta_raiz"])
                / NOME_ARQUIVO_TEXTO_OCR,
            )
        )

        try:
            abrir_caminho(caminho)
        except Exception as erro:  # noqa: BLE001
            self.janela.mostrar_erro(
                "Erro",
                (
                    "Não foi possível abrir o JSON "
                    f"do texto OCR:\n{erro}"
                ),
            )

    @Slot()
    def abrir_xml_json(self) -> None:
        if not self.ultimo_resultado:
            return

        caminho = Path(
            self.ultimo_resultado.get(
                "caminho_xml_json",
                Path(self.ultimo_resultado["pasta_raiz"])
                / NOME_ARQUIVO_XML_JSON,
            )
        )

        try:
            abrir_caminho(caminho)
        except Exception as erro:  # noqa: BLE001
            self.janela.mostrar_erro(
                "Erro",
                (
                    "Não foi possível abrir o JSON "
                    f"de XML:\n{erro}"
                ),
            )

    def _abrir_arquivo_resultado(
        self,
        chave: str,
        nome: str,
    ) -> None:
        caminho = Path(
            self.ultimo_resultado[chave]
        )

        try:
            abrir_caminho(
                caminho
            )

        except Exception as erro:  # noqa: BLE001
            self.janela.mostrar_erro(
                "Erro",
                (
                    f"Não foi possível abrir "
                    f"o {nome}:\n{erro}"
                ),
            )


# =============================================================================
# Entrada da aplicação
# =============================================================================

def main() -> None:
    # garante o arquivo de log de rastreio (rastreio_extracao.log na raiz)
    configurar_log()

    aplicativo = QApplication(
        sys.argv
    )

    aplicativo.setApplicationName(
        "Leitor de Notas Fiscais"
    )
    aplicativo.setOrganizationName(
        "AGROROBÓTICA"
    )

    aplicar_tema_global(
        aplicativo
    )

    orquestrador = (
        AplicacaoNotasFiscais()
    )
    orquestrador.mostrar()

    sys.exit(
        aplicativo.exec()
    )


if __name__ == "__main__":
    main()

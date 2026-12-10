# -*- coding: utf-8 -*-
"""Configuracoes centrais do NFReader.

Este modulo concentra os caminhos e valores padrao que precisam ser usados
pela interface e pelo orquestrador. Argumentos de execucao nao devem substituir
as configuracoes definidas aqui.
"""

from __future__ import annotations

from pathlib import Path


# Formato: major.minor.correcao.build.
BUILD_ATUAL = 125
VERSAO_SOFTWARE = "0.2.0.0"
VERSAO_SOFTWARE = "0.2.0.0"

DIRETORIO_BASE = Path(__file__).resolve().parent.parent
NOME_ARQUIVO_PREFERENCIAS = "preferences.json"
CAMINHO_PREFERENCIAS = DIRETORIO_BASE / NOME_ARQUIVO_PREFERENCIAS


# Valores usados quando o arquivo de preferencias ainda nao existe ou esta
# incompleto. A lista de campos corresponde aos campos marcados originalmente
# pela interface.
PREFERENCIAS_PADRAO = {
    "versao_software": VERSAO_SOFTWARE,
    "pasta": str(DIRETORIO_BASE),
    "usar_ocr": True,
    "apenas_adicionar": True,
    "processar_somente_faltantes": False,
    "incluir_texto_ocr_csv": False,
    "processar_xml": True,
    "gerar_texto_ocr_json": True,
    "incluir_texto_ocr_json": False,
    "forcar_ocr": False,
    "dpi": 300,
    "ocr_max_side_len": 4000,
    "ocr_text_score": 0.50,
    "campos_csv": [
        "chave_de_acesso",
        "arquivo",
        "data_emissao",
        "peso_bruto",
        "peso_liquido",
        "volume_litros",
        "produto_item",
        "produto_codigo",
        "produto_descricao",
    ],
}

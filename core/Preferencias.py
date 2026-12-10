# -*- coding: utf-8 -*-
"""Persistencia das preferencias da interface do NFReader."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .Config import (
    CAMINHO_PREFERENCIAS,
    PREFERENCIAS_PADRAO,
    VERSAO_SOFTWARE,
)


_CHAVES_BOOLEANAS = {
    "usar_ocr",
    "apenas_adicionar",
    "processar_somente_faltantes",
    "incluir_texto_ocr_csv",
    "processar_xml",
    "gerar_texto_ocr_json",
    "incluir_texto_ocr_json",
    "forcar_ocr",
}

_CHAVES_INTEIRAS = {
    "dpi",
    "ocr_max_side_len",
}


def _valor_padrao(chave: str) -> Any:
    valor = PREFERENCIAS_PADRAO.get(chave)
    if isinstance(valor, list):
        return list(valor)
    return valor


def normalizar_preferencias(valores: dict | None) -> dict:
    """Mescla valores salvos com os defaults sem aceitar tipos invalidos."""
    valores = valores if isinstance(valores, dict) else {}
    resultado = {
        chave: _valor_padrao(chave)
        for chave in PREFERENCIAS_PADRAO
    }

    for chave in resultado:
        if chave not in valores:
            continue

        valor = valores[chave]
        padrao = resultado[chave]

        if chave in _CHAVES_BOOLEANAS:
            if isinstance(valor, bool):
                resultado[chave] = valor
        elif chave in _CHAVES_INTEIRAS:
            if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                resultado[chave] = int(valor)
        elif chave == "ocr_text_score":
            if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                resultado[chave] = float(valor)
        elif chave == "campos_csv":
            if isinstance(valor, list):
                resultado[chave] = [str(item) for item in valor if item]
        elif chave in {"pasta", "versao_software"}:
            if isinstance(valor, str):
                resultado[chave] = valor
        elif isinstance(valor, type(padrao)):
            resultado[chave] = valor

    resultado["versao_software"] = VERSAO_SOFTWARE
    return resultado


class GerenciadorPreferencias:
    """Carrega e grava o estado escolhido pelo usuario."""

    def __init__(self, caminho: str | Path = CAMINHO_PREFERENCIAS):
        self.caminho = Path(caminho)

    def carregar(self) -> dict:
        if not self.caminho.exists():
            return normalizar_preferencias(None)

        try:
            with self.caminho.open("r", encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except (OSError, json.JSONDecodeError):
            return normalizar_preferencias(None)

        return normalizar_preferencias(dados)

    def salvar(self, valores: dict | None) -> dict:
        preferencias = normalizar_preferencias(valores)
        preferencias["atualizado_em"] = datetime.now().isoformat(
            timespec="seconds"
        )
        self.caminho.parent.mkdir(parents=True, exist_ok=True)

        temporario = self.caminho.with_suffix(self.caminho.suffix + ".tmp")
        with temporario.open("w", encoding="utf-8") as arquivo:
            json.dump(preferencias, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")

        os.replace(temporario, self.caminho)
        return preferencias

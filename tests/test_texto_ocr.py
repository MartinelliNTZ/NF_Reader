# -*- coding: utf-8 -*-
"""Testes do JSON externo do texto OCR (core/texto_ocr.py)."""

import tempfile
import unittest
from pathlib import Path

from core.generar_csv import construir_filas
from core.texto_ocr import (carregar_textos, montar_registro, obter_texto,
                            registrar_arquivo, resumo_confianca, salvar_textos,
                            texto_linear)

ITENS = [
    {"texto": "NF-e", "pagina": 1, "y": 100.4, "x": 50.2,
     "x0": 40.0, "x1": 60.0, "y0": 95.0, "y1": 105.0, "conf": 0.99},
    {"texto": "CHAVE 5122", "pagina": 1, "y": 120.6, "x": 200.9, "conf": 0.71},
    {"texto": "item", "pagina": 2, "y": 10.0, "x": 10.0, "conf": 0.55},
]


class TestTextoOcr(unittest.TestCase):
    def test_texto_linear_na_ordem_de_leitura(self):
        texto = texto_linear(ITENS)
        linhas = texto.splitlines()
        self.assertEqual(linhas[0], "[p1 y=100 x=50] NF-e")
        self.assertEqual(linhas[1], "[p1 y=121 x=201] CHAVE 5122")
        self.assertEqual(linhas[2], "[p2 y=10 x=10] item")

    def test_resumo_de_confianca(self):
        resumo = resumo_confianca(ITENS)
        self.assertAlmostEqual(resumo["confianca_media"], 0.75, places=4)
        self.assertAlmostEqual(resumo["confianca_minima"], 0.55, places=4)
        self.assertEqual(resumo["itens_baixa_confianca"], 2)
        self.assertIsNone(resumo_confianca([])["confianca_media"])

    def test_registro_por_arquivo(self):
        registro = montar_registro(
            "sub/8643.pdf", ITENS, origem="ocr", dpi=400,
            diagnostico={"origem": "ocr"}, hash_arquivo="abc",
        )
        self.assertEqual(registro["arquivo"], "sub/8643.pdf")
        self.assertEqual(registro["origem_texto"], "ocr")
        self.assertEqual(registro["dpi"], 400)
        self.assertEqual(registro["paginas"], 2)
        self.assertEqual(registro["quantidade_itens"], 3)
        self.assertEqual(len(registro["texto_por_pagina"]), 2)
        self.assertEqual(len(registro["itens"]), 3)
        self.assertEqual(registro["itens"][0]["texto"], "NF-e")
        self.assertEqual(registro["itens"][0]["conf"], 0.99)
        self.assertEqual(registro["hash_arquivo"], "abc")
        self.assertIn("[p1 y=100 x=50] NF-e", registro["texto"])

    def test_salvar_e_carregar_e_acumular(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "ocr_textos.json"

            acervo = carregar_textos(caminho)
            self.assertEqual(acervo["arquivos"], {})

            registrar_arquivo(
                acervo, "a.pdf",
                montar_registro("a.pdf", ITENS[:1], origem="ocr"))
            salvar_textos(acervo, caminho)

            lido = carregar_textos(caminho)
            self.assertEqual(lido["total_arquivos"], 1)
            self.assertIn("a.pdf", lido["arquivos"])
            self.assertEqual(obter_texto(lido, "a.pdf"),
                             "[p1 y=100 x=50] NF-e")

            registrar_arquivo(
                lido, "b.pdf",
                montar_registro("b.pdf", ITENS[1:], origem="texto"))
            salvar_textos(lido, caminho)

            final = carregar_textos(caminho)
            self.assertEqual(sorted(final["arquivos"]), ["a.pdf", "b.pdf"])
            self.assertEqual(final["total_arquivos"], 2)

    def test_carregar_formato_antigo(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "ocr_textos.json"
            caminho.write_text(
                '{"a.pdf": {"texto": "TEXTO"}}', encoding="utf-8")
            lido = carregar_textos(caminho)
            self.assertEqual(lido["total_arquivos"], 1)
            self.assertEqual(obter_texto(lido, "a.pdf"), "TEXTO")

    def test_arquivo_corrompido_nao_quebra(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "ocr_textos.json"
            caminho.write_text("{invalido", encoding="utf-8")
            self.assertEqual(carregar_textos(caminho)["arquivos"], {})


class TestCsvComTextoExterno(unittest.TestCase):
    def _dados(self, texto_ocr=None):
        nota = {
            "arquivo": "8643.pdf",
            "caminho_relativo": "8643.pdf",
            "produtos": [{"codigo": "P015", "descricao": "MAP"}],
        }
        if texto_ocr is not None:
            nota["texto_ocr"] = texto_ocr
        return {"chave": nota}

    def test_csv_usa_o_campo_quando_existe(self):
        cab, filas = construir_filas(
            self._dados("TEXTO DO CAMPO"), incluir_ocr=True,
            colunas=["arquivo"])
        self.assertEqual(cab, ["arquivo", "texto_ocr"])
        self.assertEqual(filas[0][-1], "TEXTO DO CAMPO")

    def test_csv_usa_o_json_externo_quando_falta_o_campo(self):
        textos = {"arquivos": {"8643.pdf": {"texto": "TEXTO EXTERNO"}}}
        _cab, filas = construir_filas(
            self._dados(), incluir_ocr=True, colunas=["arquivo"],
            textos_ocr=textos)
        self.assertEqual(filas[0][-1], "TEXTO EXTERNO")

    def test_csv_sem_texto_fica_vazio(self):
        _cab, filas = construir_filas(
            self._dados(), incluir_ocr=True, colunas=["arquivo"])
        self.assertEqual(filas[0][-1], "")


if __name__ == "__main__":
    unittest.main()

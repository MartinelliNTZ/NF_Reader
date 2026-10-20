# -*- coding: utf-8 -*-
"""Testes do orquestrador (NF_reader.processar_pasta / mesclagem XML)."""

import json
import tempfile
import unittest
from pathlib import Path

from NF_reader import mesclar_com_xml, processar_pasta

try:  # executado por tests/run_tests.py (tests no sys.path)
    from test_extrair_xml import CHAVE, xml_padrao
except ImportError:  # executado como tests.test_nf_reader
    from tests.test_extrair_xml import CHAVE, xml_padrao


class TestMesclagemXml(unittest.TestCase):
    def test_xml_prevalece_e_texto_ocr_e_preservado(self):
        existente = {
            "chave_de_acesso": "ANTIGA",
            "valor_da_nota": 10.0,
            "texto_ocr": "TEXTO DO OCR",
            "produtos": [{"codigo": "OCR"}],
            "emitente": {"razao_social": "NOME DO OCR"},
        }
        vindo_do_xml = {
            "chave_de_acesso": CHAVE,
            "valor_da_nota": 215380.4,
            "texto_ocr": None,
            "produtos": [{"codigo": "P015"}],
            "emitente": {"razao_social": "NOME DO XML",
                         "cnpj_cpf": "46.677.860/0004-08"},
        }

        resultado = mesclar_com_xml(vindo_do_xml, existente)

        self.assertEqual(resultado["chave_de_acesso"], CHAVE)
        self.assertEqual(resultado["valor_da_nota"], 215380.4)
        self.assertEqual(resultado["texto_ocr"], "TEXTO DO OCR")
        self.assertEqual(resultado["produtos"], [{"codigo": "P015"}])
        self.assertEqual(resultado["emitente"]["razao_social"], "NOME DO XML")
        self.assertEqual(resultado["emitente"]["cnpj_cpf"],
                         "46.677.860/0004-08")

    def test_mesclagem_com_registro_inexistente(self):
        self.assertEqual(mesclar_com_xml({"a": 1}, None), {"a": 1})
        self.assertEqual(mesclar_com_xml(None, {"a": 1}), {"a": 1})


class TestPipelineComXml(unittest.TestCase):
    def test_pasta_apenas_com_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            (raiz / "nota.xml").write_text(xml_padrao(), encoding="utf-8")

            resultado = processar_pasta(
                raiz,
                usar_ocr=False,
                processar_xml=True,
                gerar_texto_ocr_json=True,
                campos_csv=None,
            )

            self.assertNotIn("erro", resultado)
            self.assertEqual(resultado["quantidade_pdfs"], 0)
            self.assertEqual(resultado["quantidade_xml"], 1)
            self.assertEqual(resultado["xml_processados"], 1)
            self.assertEqual(resultado["xml_falhas"], 0)
            self.assertEqual(resultado["falhas"], 0)
            self.assertEqual(resultado["linhas_csv"], 1)

            principal = json.loads(
                Path(resultado["caminho_json"]).read_text(encoding="utf-8"))
            self.assertIn(CHAVE, principal)
            self.assertNotIn("texto_ocr", principal[CHAVE])

            xml_json = json.loads(
                Path(resultado["caminho_xml_json"]).read_text(
                    encoding="utf-8"))
            self.assertEqual(xml_json["quantidade_notas"], 1)
            self.assertIn(CHAVE, xml_json["notas"])
            self.assertIn("xml", xml_json["notas"][CHAVE])

            csv_texto = Path(resultado["caminho_csv"]).read_text(
                encoding="utf-8-sig")
            self.assertIn("FOSFATO MONOAMONICO", csv_texto)

    def test_pasta_vazia_devolve_erro(self):
        with tempfile.TemporaryDirectory() as tmp:
            resultado = processar_pasta(tmp, usar_ocr=False)
            self.assertIn("erro", resultado)
            self.assertIn("PDF", resultado["erro"])


if __name__ == "__main__":
    unittest.main()

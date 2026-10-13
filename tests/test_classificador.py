# -*- coding: utf-8 -*-
"""Testes do classificador/ padronizador de insumos agricolas."""

import unittest

from core.classificador_produtos import (CATEGORIAS, classificar,
                                         extrair_formulacao,
                                         reconstruir_descricao)


class TestReconstrucao(unittest.TestCase):
    def test_formulas_quebradas_pelo_ocr(self):
        casos = {
            "FosfatoMonoamonico11%N-52%P205- Granulado":
                "Fosfato Monoam\u00f4nico 11% N - 52% P2O5 - Granulado",
            "FosfatoMonoamonico11%N-52%P2O5":
                "Fosfato Monoam\u00f4nico 11% N - 52% P2O5",
            "CLORETO DE POTASSIO": "Cloreto de Pot\u00e1ssio",
            "CALCARIO DOLOMITICO": "Calc\u00e1rio Dolom\u00edtico",
            "GESSO AGRICOLA": "Gesso Agr\u00edcola",
            "OLEO DIESEL S10": "\u00d3leo Diesel S10",
        }
        for entrada, esperado in casos.items():
            self.assertEqual(reconstruir_descricao(entrada), esperado, entrada)

    def test_nao_inventa_nem_apaga_conteudo(self):
        # palavras desconhecidas sao preservadas (apenas espacamento/caixa)
        entrada = "PRODUTO XYZ-999/2024 LOTE A"
        saida = reconstruir_descricao(entrada)
        for pedaco in ("XYZ", "999/2024", "A"):
            self.assertIn(pedaco, saida)
        self.assertTrue(saida.upper().startswith("PRODUTO"))
        self.assertIn("LOTE", saida.upper())
        self.assertIsNone(reconstruir_descricao(None))
        self.assertIsNone(reconstruir_descricao("   "))

    def test_formulacao_npk(self):
        form = extrair_formulacao("06-30-06 C/0,5ZN")
        self.assertEqual(form["grau"], "06-30-06")
        self.assertEqual(form["micronutrientes"], ["0,5% Zn"])
        form2 = extrair_formulacao("FosfatoMonoamonico11%N-52%P205-")
        self.assertEqual(form2["n"], 11)
        self.assertEqual(form2["p2o5"], 52)
        self.assertIsNone(form2["k2o"])


class TestClassificacao(unittest.TestCase):
    def test_tabela_de_exemplos_do_projeto(self):
        casos = [
            ("FosfatoMonoamonico11%N-52%P205- Granulado",
             "Fosfato Monoam\u00f4nico (MAP)", "Fertilizante mineral",
             "Fosfatado"),
            ("CLORETO DE POTASSIO", "Cloreto de Pot\u00e1ssio (KCl)",
             "Fertilizante mineral", "Pot\u00e1ssico"),
            ("UREIA 46%", "Ureia", "Fertilizante mineral", "Nitrogenado"),
            ("CALCARIO DOLOMITICO", "Calc\u00e1rio Dolom\u00edtico",
             "Corretivo de solo", "Dolom\u00edtico"),
            ("GESSO AGRICOLA", "Gesso Agr\u00edcola", "Condicionador de solo",
             "Gesso agr\u00edcola"),
            ("OLEO DIESEL S10", "Diesel S10", "Combust\u00edvel", "Diesel"),
        ]
        for texto, nome, categoria, sub in casos:
            got = classificar(texto)
            self.assertEqual(got["nome_produto_normalizado"], nome, texto)
            self.assertEqual(got["categoria"], categoria, texto)
            self.assertEqual(got["subcategoria"], sub, texto)
            self.assertIn(got["confianca_classificacao"], ("alta", "media"))

    def test_npk_formulado(self):
        got = classificar("06-30-06 C/0,5ZN")
        self.assertEqual(got["nome_produto_normalizado"],
                         "NPK 06-30-06 + 0,5% Zn")
        self.assertEqual(got["categoria"], "Fertilizante mineral")
        self.assertEqual(got["subcategoria"], "Formulado")

    def test_produtos_com_formulacoes_semelhantes_e_nomes_diferentes(self):
        map_ = classificar("FosfatoMonoamonico11%N-52%P205")
        dap = classificar("FOSFATO DIAMONICO 18-46-00")
        npk1 = classificar("06-30-06")
        npk2 = classificar("20-05-20")
        self.assertEqual(map_["nome_produto_normalizado"],
                         "Fosfato Monoam\u00f4nico (MAP)")
        self.assertEqual(dap["nome_produto_normalizado"],
                         "Fosfato Diam\u00f4nico (DAP)")
        self.assertNotEqual(npk1["nome_produto_normalizado"],
                            npk2["nome_produto_normalizado"])
        self.assertEqual(npk2["nome_produto_normalizado"], "NPK 20-05-20")

    def test_caracteristica_nao_e_produto(self):
        got = classificar("Granulado")
        self.assertIsNone(got["nome_produto_normalizado"])
        self.assertTrue(got["revisao_manual"])
        self.assertIn("granulado", got["caracteristicas"])
        got2 = classificar("FosfatoMonoamonico11%N-52%P205- Granulado")
        self.assertIn("granulado", got2["caracteristicas"])
        self.assertNotEqual(got2["nome_produto_normalizado"], "Granulado")

    def test_descricao_sem_evidencia_fica_para_revisao(self):
        got = classificar("PRODUTO XYZ-999 LOTE A")
        self.assertIsNone(got["nome_produto_normalizado"])
        self.assertEqual(got["categoria"],
                         CATEGORIAS["NAO_CLASSIFICADO"]["nome"])
        self.assertTrue(got["revisao_manual"])
        self.assertEqual(got["confianca_classificacao"], "baixa")

    def test_ncm_nao_nomeia_produto(self):
        got = classificar("PRODUTO XYZ-999", ncm="31054000")
        self.assertIsNone(got["nome_produto_normalizado"])
        self.assertTrue(got["revisao_manual"])
        self.assertEqual(got["categoria"], "Fertilizante mineral")

    def test_defensivos_biologicos_e_combustiveis(self):
        casos = {
            "GLIFOSATO 480 SL": ("Defensivo agr\u00edcola", "Herbicida"),
            "MANCOZEB 800 WP": ("Defensivo agr\u00edcola", "Fungicida"),
            "IMIDACLOPRIDO 600 FS": ("Defensivo agr\u00edcola", "Inseticida"),
            "INOCULANTE BRADYRHIZOBIUM": ("Produto biol\u00f3gico",
                                          "Inoculante"),
            "GASOLINA COMUM": ("Combust\u00edvel", "Gasolina"),
            "ARLA 32": ("Combust\u00edvel", "ARLA 32"),
            "SEMENTE DE SOJA MONSOY": ("Semente", "Soja"),
        }
        for texto, (categoria, sub) in casos.items():
            got = classificar(texto)
            self.assertEqual(got["categoria"], categoria, texto)
            self.assertEqual(got["subcategoria"], sub, texto)


if __name__ == "__main__":
    unittest.main(verbosity=2)
# -*- coding: utf-8 -*-
"""Testes da reconstrucao da tabela de produtos (Etapas C/D/E).

Cobre os casos obrigatorios do enunciado:
  * descricao quebrada em varias linhas (nao pode virar 2 produtos);
  * nota com varios produtos (cada um com seus proprios valores);
  * impostos/anotacoes perto das quantidades nao criam item falso;
  * produto sem codigo comercial;
  * peso/coluna deslocada e documento em outra escala;
  * "Granulado" nunca vira produto.
"""

import unittest

from tests.util_testes import (carregar_fixtures, item, itens_de_texto_ocr,
                               produtos_da_nota)
from core.tabela_produtos import (classificar_rotulo_coluna,
                                  extrair_produtos_do_documento,
                                  quebrar_token,
                                  recuperar_celulas_fiscais_coladas,
                                  regiao_produtos)

# ---------------------------------------------------------------------------
# Gerador de tabela de produtos sintetica (para casos que nao existem no lote)
# ---------------------------------------------------------------------------

COLUNAS_TESTE = (
    ("codigo", 250, "CODIGO"),
    ("descricao", 480, "DESCRICAODOPRODUTO"),
    ("ncm", 900, "NCMSH"),
    ("origem_cst", 1040, "ORIG/CST"),
    ("cfop", 1140, "CFOP"),
    ("unidade", 1240, "UND"),
    ("quantidade", 1360, "QTDE"),
    ("valor_unitario", 1490, "VLRUNIT"),
    ("desconto", 1600, "DESC"),
    ("valor_total", 1730, "VLRTOTAL"),
    ("bc_icms", 1960, "BCICMS"),
    ("valor_icms", 2090, "VLRICMS"),
    ("valor_ipi", 2210, "VLRIPI"),
)


def tabela_sintetica(linhas, escala=1.0, y0=1400.0, passo=30.0):
    """Monta os itens do OCR de uma tabela de produtos sintetica.

    ``linhas`` = lista de dicts {campo: texto}; a chave especial "secao" emite
    o titulo DADOS DO PRODUTO/SERVICOS e "fim" emite DADOS ADICIONAIS.
    """
    itens = [item("DADOSDOPRODUTO/SERVICOS", 300 * escala,
                  (y0 - passo) * escala)]
    itens.extend(item(label, x * escala, (y0 + passo * 0.5) * escala)
                 for _c, x, label in COLUNAS_TESTE)
    for i, linha in enumerate(linhas, 1):
        y = (y0 + passo * i) * escala
        for campo, x, _label in COLUNAS_TESTE:
            valor = linha.get(campo)
            if valor is None:
                continue
            for texto in str(valor).split("\n"):
                itens.append(item(texto, x * escala, y))
    fim = (y0 + passo * (len(linhas) + 1.5)) * escala
    itens.append(item("DADOSADICIONAIS", 300 * escala, fim))
    return itens


MAP_LINHA = {"codigo": "P015", "descricao": "FosfatoMonoamonico11%N-52%P205-",
             "ncm": "31054000", "origem_cst": "6/20", "cfop": "5102",
             "unidade": "TON", "quantidade": "37,0000",
             "valor_unitario": "5.821,0919", "valor_total": "215.380,40",
             "bc_icms": "12.664,37", "valor_icms": "2.152,94",
             "valor_ipi": "0.0017,000.00"}


class TestTabelaReal(unittest.TestCase):
    """Casos reais (texto do OCR armazenado) - sem reexecutar o OCR."""

    @classmethod
    def setUpClass(cls):
        cls.fixtures = carregar_fixtures()

    def _produtos(self, arquivo):
        return produtos_da_nota(arquivo, self.fixtures)

    def test_um_unico_produto_em_todas_as_notas(self):
        for arquivo in sorted(self.fixtures):
            prods = self._produtos(arquivo)
            self.assertEqual(len(prods), 1, f"{arquivo}: {prods}")

    def test_descricao_completa_ordenada(self):
        for arquivo in sorted(self.fixtures):
            prod = self._produtos(arquivo)[0]
            desc = prod["descricao"]
            self.assertIn("FosfatoMonoamonico", desc, arquivo)
            self.assertIn("Granulado", desc, arquivo)
            # a caracteristica vem DEPOIS do nome (ordem de leitura do OCR)
            self.assertLess(desc.index("FosfatoMonoamonico"),
                            desc.index("Granulado"), arquivo)

    def test_campos_numericos_de_cada_nota(self):
        esperado = {"8643.pdf": ("37,0000", "5.821,0919", "215.380.40"),
                    "8646.pdf": ("37.0000", "5.821,0919", "215.380.40"),
                    "8649.pdf": ("37,0000", "5.821,0919", "215.380,40")}
        for arquivo, (qtde, unit, total) in esperado.items():
            prod = self._produtos(arquivo)[0]
            self.assertEqual(prod["quantidade"], qtde, arquivo)
            self.assertEqual(prod["valor_unitario"], unit, arquivo)
            self.assertEqual(prod["valor_total"], total, arquivo)

    def test_codigo_e_unidade(self):
        for arquivo in sorted(self.fixtures):
            prod = self._produtos(arquivo)[0]
            self.assertEqual(prod["codigo"], "P015", arquivo)
            self.assertEqual(prod["unidade"], "TON", arquivo)
            self.assertEqual(prod["ncm"], "31054000", arquivo)

    def test_observacoes_separadas_da_descricao(self):
        for arquivo in sorted(self.fixtures):
            prod = self._produtos(arquivo)[0]
            self.assertNotIn("Obs", prod["descricao"], arquivo)
            self.assertNotIn("Lote", prod["descricao"], arquivo)
            self.assertTrue(prod["observacoes"], arquivo)
            self.assertTrue(any("Lote" in o or "Lotc" in o or "Lolc" in o
                                for o in prod["observacoes"]), arquivo)

    def test_granulado_nunca_e_produto(self):
        for arquivo in sorted(self.fixtures):
            for prod in self._produtos(arquivo):
                self.assertNotEqual(prod["descricao"].strip(), "Granulado",
                                    arquivo)


class TestTabelaSintetica(unittest.TestCase):
    """Casos de OCR degradado / layouts diferentes (documentos sinteticos)."""

    def test_rotulos_de_coluna_deformados(self):
        casos = {"VLRUNTT": "valor_unitario", "VLRLNIT": "valor_unitario",
                 "VLRUNT": "valor_unitario", "GCICMS": "valor_icms",
                 "NCMSH": "ncm", "ORIGICST": "origem_cst",
                 "DESCRICAODOPRODUTO": "descricao", "ALIQUOTAS": "aliquota",
                 "VLRTOTAL": "valor_total", "QTD": "quantidade"}
        for texto, esperado in casos.items():
            self.assertEqual(classificar_rotulo_coluna(texto), esperado, texto)
        for texto in ("1234", "ICMSIPI", "Lote:IMP197022-Qtde:37:"):
            self.assertIsNone(classificar_rotulo_coluna(texto), texto)

    def test_layout_ocr_com_secao_deformada_e_cfop_unidade_colados(self):
        itens = [item("OADOS DO PRODUTOISERYICO", 100.0, 100.0),
                 item("DADOSADICIONAIS", 100.0, 300.0)]
        ini, fim, _pagina = regiao_produtos(itens)
        self.assertEqual(ini, 100.0)
        self.assertEqual(fim, 300.0)
        self.assertEqual(quebrar_token("6101丨TO"), ["6101", "TO"])

    def test_cabecalho_descricao_longo_e_deformado(self):
        """O cabecalho da coluna mais larga do DANFE tem 25-35 letras.

        Sem reconhece-lo a tabela fica sem coluna de descricao e nenhum item e
        criado (era o caso dos DANFEs de CALCARIO/KCL).
        """
        for texto in ("DESCRICAODOSPRODUTOSESERVICOS",
                      "DESCRICAODOSPRODUTOS",
                      "DSCRRCAODOSPREIOSSI RXRC S",
                      "DESCRICAOPRODUTOSESERVICOS",
                      "DESCRICAO"):
            self.assertEqual(classificar_rotulo_coluna(texto), "descricao",
                             texto)
        # 'DESCONTO' comeca com 'desc' mas continua sendo desconto
        self.assertEqual(classificar_rotulo_coluna("DESCONTO"), "desconto")
        self.assertEqual(classificar_rotulo_coluna("DESC"), "desconto")

    def test_tabela_com_cabecalho_descricao_longo(self):
        itens = tabela_sintetica([MAP_LINHA])
        for e in itens:
            if e["texto"] == "DESCRICAODOPRODUTO":
                e["texto"] = "DESCRICAODOSPRODUTOSESERVICOS"
        prods = extrair_produtos_do_documento(itens)
        self.assertEqual(len(prods), 1)
        self.assertIn("FosfatoMonoamonico", prods[0]["descricao"])

    def test_descricao_inferida_com_cabecalho_ilegivel(self):
        """Cabecalho destruido ('DISCRKAOOSPR...'): a coluna de descricao e
        ancorada na primeira linha e o item deixa de ser perdido - mas o
        proprio token do cabecalho NAO pode virar um produto falso."""
        itens = [
            item("DADOSDOPRODUTO/SERVICOS", 300.0, 1390.0),
            item("DISCRKAOOSPR IOSSIRXCS", 424.0, 1420.0),
            item("NCM", 900.0, 1420.0),
            item("CFOP", 1140.0, 1420.0),
            item("UND", 1240.0, 1420.0),
            item("QTDE", 1360.0, 1420.0),
            item("VLRUNIT", 1490.0, 1420.0),
            item("VLRTOTAL", 1730.0, 1420.0),
            item("CLORETOPOTASSIO60K20GRANULA", 452.0, 1450.0),
            item("31042000", 900.0, 1450.0),
            item("5102", 1140.0, 1450.0),
            item("TN", 1240.0, 1450.0),
            item("48,0000", 1360.0, 1450.0),
            item("4.867,26", 1490.0, 1450.0),
            item("233.628,86", 1730.0, 1450.0),
            item("DADOSADICIONAIS", 300.0, 1500.0),
        ]
        prods = extrair_produtos_do_documento(itens)
        self.assertEqual(len(prods), 1, prods)
        self.assertIn("CLORETOPOTASSIO", prods[0]["descricao"])
        self.assertEqual(prods[0]["unidade"], "TN")
        self.assertEqual(prods[0]["quantidade"], "48,0000")
        self.assertEqual(prods[0]["valor_total"], "233.628,86")

    def test_celula_fiscal_colada_e_recuperada(self):
        """OCR colado 'VALOR IPI + ALIQUOTA' -> separado pela aliquota do ICMS."""
        prod = {"bc_icms": "12.664,37", "valor_icms": "2.152,94",
                "valor_ipi": None, "aliquota": "0,0017,000,00"}
        self.assertTrue(recuperar_celulas_fiscais_coladas(prod))
        self.assertEqual(prod["aliquota"], "17,00")
        self.assertEqual(prod["valor_ipi"], "0,00")
        self.assertTrue(any("separada" in a for a in prod["alertas"]))

    def test_celula_fiscal_colada_sem_testemunha_nao_e_mexida(self):
        """Sem base/valor de ICMS nao ha como confirmar: nada e adivinhado."""
        prod = {"bc_icms": None, "valor_icms": None, "valor_ipi": None,
                "aliquota": "0,0017,000", "alertas": []}
        self.assertFalse(recuperar_celulas_fiscais_coladas(prod))
        self.assertEqual(prod["aliquota"], "0,0017,000")
        self.assertIsNone(prod["valor_ipi"])

    def test_descricao_na_mesma_linha_e_na_linha_seguinte(self):
        for y_continuacao in (1432.0, 1455.0):
            itens = tabela_sintetica([MAP_LINHA])
            itens.append(item("Granulado", 480.0, y_continuacao))
            prods = extrair_produtos_do_documento(itens)
            self.assertEqual(len(prods), 1, f"y={y_continuacao}: {prods}")
            self.assertIn("Granulado", prods[0]["descricao"])
            self.assertIn("FosfatoMonoamonico", prods[0]["descricao"])
            self.assertTrue(prods[0]["descricao"].startswith("Fosfato"))

    def test_tres_produtos_com_valores_proprios(self):
        linhas = [
            {"codigo": "URE10", "descricao": "UREIA 46%", "ncm": "31021000",
             "unidade": "TON", "quantidade": "10,0000",
             "valor_unitario": "3.000,00", "valor_total": "30.000,00"},
            {"codigo": "KCL15", "descricao": "CLORETO DE POTASSIO",
             "ncm": "31042000", "unidade": "TON", "quantidade": "15,0000",
             "valor_unitario": "4.000,00", "valor_total": "60.000,00"},
            {"codigo": "MAP12", "descricao": "FosfatoMonoamonico11%N-52%P205-",
             "ncm": "31054000", "unidade": "TON", "quantidade": "12,0000",
             "valor_unitario": "5.000,00", "valor_total": "60.000,00"},
        ]
        prods = extrair_produtos_do_documento(tabela_sintetica(linhas))
        self.assertEqual(len(prods), 3)
        self.assertEqual([p["codigo"] for p in prods],
                         ["URE10", "KCL15", "MAP12"])
        self.assertEqual([p["quantidade"] for p in prods],
                         ["10,0000", "15,0000", "12,0000"])
        self.assertEqual([p["valor_total"] for p in prods],
                         ["30.000,00", "60.000,00", "60.000,00"])

    def test_produto_sem_codigo_comercial(self):
        linhas = [{"descricao": "UREIA 46%", "unidade": "TON",
                   "quantidade": "10,0000", "valor_unitario": "3.000,00",
                   "valor_total": "30.000,00"}]
        prods = extrair_produtos_do_documento(tabela_sintetica(linhas))
        self.assertEqual(len(prods), 1)
        self.assertIsNone(prods[0]["codigo"])
        self.assertEqual(prods[0]["unidade"], "TON")
        self.assertEqual(prods[0]["valor_total"], "30.000,00")

    def test_banda_de_impostos_em_linha_separada(self):
        linha = dict(MAP_LINHA)
        linha.pop("bc_icms")
        linha.pop("valor_icms")
        itens = tabela_sintetica([linha])
        itens.append(item("12.664,37", 1960.0, 1452.0))
        itens.append(item("2.152,94", 2090.0, 1452.0))
        prods = extrair_produtos_do_documento(itens)
        self.assertEqual(len(prods), 1)
        self.assertEqual(prods[0]["bc_icms"], "12.664,37")
        self.assertEqual(prods[0]["valor_icms"], "2.152,94")

    def test_documento_em_outra_escala(self):
        base = extrair_produtos_do_documento(tabela_sintetica([MAP_LINHA]))
        ampliado = extrair_produtos_do_documento(
            tabela_sintetica([MAP_LINHA], escala=2.0, y0=2900.0, passo=60.0))
        self.assertEqual(len(base), 1)
        self.assertEqual(len(ampliado), 1)
        for campo in ("codigo", "unidade", "quantidade", "valor_total"):
            self.assertEqual(base[0][campo], ampliado[0][campo], campo)

    def test_impostos_proximos_da_quantidade_nao_viram_item(self):
        """Linha sem descricao nao cria item, mesmo com muitos numeros."""
        itens = tabela_sintetica([MAP_LINHA])
        itens.append(item("12.664,37", 1960.0, 1440.0))
        itens.append(item("2.152,94", 2090.0, 1440.0))
        prods = extrair_produtos_do_documento(itens)
        self.assertEqual(len(prods), 1)
        self.assertEqual(prods[0]["codigo"], "P015")

    def test_regiao_de_produtos_ancorada_nas_secoes(self):
        itens = tabela_sintetica([MAP_LINHA])
        ini, fim, _pag = regiao_produtos(itens)
        self.assertIsNotNone(ini)
        self.assertIsNotNone(fim)
        self.assertLess(ini, fim)


if __name__ == "__main__":
    unittest.main(verbosity=2)


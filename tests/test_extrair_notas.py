# -*- coding: utf-8 -*-
"""Testes ponta a ponta (Etapas C a F) sobre o OCR armazenado dos PDFs reais.

Valida o que o algoritmo DEVE entregar nos arquivos do lote (8673..8696) e a
deduplicacao entre execucoes. Nao reexecuta o OCR: usa as fixtures de texto.
"""

import unittest

from tests.util_testes import carregar_fixtures, item, nota_da_fixture
from core.extrair_notas import (chave_do_registro, fundir_registro,
                                procurar_registro)

CHAVE_8643 = "51220723704333000601550010000086431283821809"
CHAVE_8647 = "51220723704333000601550010000086471969573617"
CHAVE_BOGUS_8647 = "21220723704333000601550010000086471969573618"

PESO_LIQUIDO = {"8643.pdf": 37000.0, "8645.pdf": 37000.0, "8646.pdf": 37000.0,
                "8647.pdf": 36000.0, "8649.pdf": 37000.0, "8662.pdf": 48000.0,
                "8694.pdf": 32000.0, "8696.pdf": 36000.0}


class TestNotasReais(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = carregar_fixtures()
        cls.notas = {arquivo: nota_da_fixture(arquivo, cls.fixtures)
                     for arquivo in cls.fixtures}

    def test_chave_confirmada_em_seis_notas(self):
        for arquivo, nota in self.notas.items():
            if arquivo in ("8647.pdf", "8649.pdf"):
                # 8647 tem a base completa de 43 digitos, mas o DV nao foi
                # lido; 8649 tem apenas 42 digitos.
                continue
            self.assertTrue(nota["chave_valida"], arquivo)
            self.assertTrue(nota["chave_de_acesso"].startswith("51"),
                            f"{arquivo}: UF deve ser MT (51)")

    def test_8647_preserva_a_chave_parcial_e_separa_o_dv(self):
        nota = self.notas["8647.pdf"]
        self.assertEqual(nota["chave_de_acesso"], CHAVE_8647[:43])
        self.assertFalse(nota["chave_valida"])
        self.assertEqual(nota["chave_dv_estimado"], CHAVE_8647[-1])
        self.assertEqual(nota["chave_reconstruida"], CHAVE_8647)
        self.assertIn("43 digitos lidos", nota["chave_metodo"])
        self.assertEqual(nota["chave_uf"], "MT")
        self.assertFalse(nota["chave_candidatos"][0]["dv_valido"])
        self.assertTrue(nota["chave_candidatos"][0]["dv_estimado_valido"])
        for candidato in nota["chave_candidatos"]:
            self.assertNotEqual(candidato["chave"], CHAVE_BOGUS_8647)

    def test_8649_sem_chave_valida_fica_parcial(self):
        nota = self.notas["8649.pdf"]
        self.assertIsNone(nota["chave_de_acesso"])
        self.assertFalse(nota["chave_valida"])
        self.assertEqual(nota["status_extracao"], "parcial")
        self.assertTrue(nota["motivo_extracao_parcial"])
        self.assertTrue(any("chave" in a for a in nota["alertas"]))

    def test_numero_serie_e_data(self):
        for arquivo, nota in self.notas.items():
            numero_arquivo = int(arquivo[:4])
            self.assertEqual(nota["numero_nota_normalizado"], numero_arquivo,
                             arquivo)
            self.assertEqual(nota["serie"], "1", arquivo)
            self.assertRegex(nota["data_emissao"], r"^\d{2}/\d{2}/2022$",
                             arquivo)

    def test_pesos(self):
        for arquivo, peso in PESO_LIQUIDO.items():
            nota = self.notas[arquivo]
            self.assertEqual(nota["peso_liquido"], peso, arquivo)
            self.assertEqual(nota["peso_bruto"], 0, arquivo)
            self.assertEqual(nota["peso_estimado_kg"], peso, arquivo)
            self.assertIsNone(nota["volume_litros"], arquivo)
            self.assertTrue(any("peso bruto = 0" in a
                                for a in nota["alertas"]), arquivo)

    def test_produto_unico_e_classificado(self):
        for arquivo, nota in self.notas.items():
            self.assertEqual(len(nota["produtos"]), 1, arquivo)
            prod = nota["produtos"][0]
            self.assertEqual(prod["codigo"], "P015", arquivo)
            self.assertEqual(prod["unidade"], "TON", arquivo)
            self.assertEqual(prod["ncm"], "31054000", arquivo)
            self.assertEqual(prod["cfop"], "5102", arquivo)
            self.assertEqual(prod["nome_produto_normalizado"],
                             "Fosfato Monoam\u00f4nico (MAP)", arquivo)
            self.assertEqual(prod["categoria"], "Fertilizante mineral")
            self.assertEqual(prod["subcategoria"], "Fosfatado")
            self.assertEqual(prod["confianca_classificacao"], "alta")
            self.assertEqual(prod["formulacao"], "11% N - 52% P2O5")
            self.assertFalse(prod["revisao_manual"], arquivo)

    def test_auditoria_e_rastreabilidade(self):
        nota = self.notas["8643.pdf"]
        aud = nota["auditoria"]
        self.assertEqual(aud["chave_de_acesso"]["valor"], CHAVE_8643)
        self.assertEqual(aud["numero_nota"]["valor"], "008643")
        self.assertEqual(aud["peso_liquido"]["valor_normalizado"], 37000.0)
        self.assertEqual(aud["peso_bruto"]["valor_normalizado"], 0)
        self.assertEqual(aud["produtos"][0]["item"], 1)
        self.assertEqual(aud["produtos"][0]["evidencia"]["pagina"], 1)
        self.assertIn("descricao", aud["tabela_produtos"]["colunas"])
        self.assertEqual(aud["produtos"][0]["nome_produto_normalizado"],
                         "Fosfato Monoam\u00f4nico (MAP)")

    def test_status_e_revisao_manual(self):
        nota = self.notas["8643.pdf"]
        self.assertEqual(nota["status_extracao"], "completa")
        # a extracao esta completa, mas o DOCUMENTO merece verificacao
        self.assertTrue(nota["revisao_manual"])
        self.assertIsInstance(nota["alertas"], list)

    def test_registro_nao_guarda_chaves_internas(self):
        for arquivo, nota in self.notas.items():
            internas = [k for k in nota if k.startswith("_")]
            self.assertEqual(internas, [], arquivo)


class TestCamposBasicos(unittest.TestCase):
    """Regressoes dos padroes de captura de valores."""

    def test_valor_monetario_nao_pega_pedaco(self):
        """'215.380,4' (decimal cortado no OCR) nao pode virar '215.38'."""
        from core.extrair_notas import REG_VALOR, REG_VALOR_TOL, pegar_valor
        itens = [item("VALORTOTALDOSPRODUTOS", 100.0, 100.0),
                 item("215.380,4", 300.0, 100.0)]
        self.assertEqual(pegar_valor(itens, ["valortotaldosprodutos"],
                                     REG_VALOR_TOL), "215.380,4")
        self.assertIsNone(pegar_valor(itens, ["valortotaldosprodutos"],
                                      REG_VALOR))
        itens2 = [item("VALORTOTALDOSPRODUTOS", 100.0, 100.0),
                  item("215.380,40", 300.0, 100.0)]
        self.assertEqual(pegar_valor(itens2, ["valortotaldosprodutos"],
                                     REG_VALOR), "215.380,40")

    def test_data_e_cnpj(self):
        from core.extrair_notas import REG_DATA, pegar_valor
        itens = [item("DATADEEMISSAO", 100.0, 100.0),
                 item("15/07/2022", 300.0, 100.0)]
        self.assertEqual(pegar_valor(itens, ["datadeemissao"], REG_DATA),
                         "15/07/2022")

    def test_layout_fragmentado_recupera_numero_data_total_e_pesos(self):
        from core.extrair_notas import (campos_basicos, extrair_numero_nota,
                                        extrair_pesos)
        itens = [
            item("N\ufffd. 000.033.744", 1222, 555),
            item("DATA DA EMISSAO", 2185, 878),
            item("17.10.2020", 2262, 924),
            item("V.TOTAL DA NOTA", 2307, 1398),
            item("38.786,60", 2368, 1446),
            item("PESO BRUTO", 1594, 1693),
            item("PESO LIQUIDO", 2088, 1693),
            item("38.076,000", 1897, 1740),
            item("38.000,000", 2358, 1740),
        ]
        numero, _ = extrair_numero_nota(itens)
        basicos = campos_basicos(itens)
        pesos = extrair_pesos(itens)
        self.assertEqual(numero, "000033744")
        self.assertEqual(basicos["data_emissao"]["valor"], "17/10/2020")
        self.assertEqual(basicos["valor_da_nota"]["valor"], "38.786,60")
        self.assertEqual(pesos, {"peso_bruto": "38.076,000",
                                 "peso_liquido": "38.000,000"})


class TestDeduplicacao(unittest.TestCase):
    """Execucoes sucessivas nao podem criar versoes duplicadas da mesma nota."""

    @classmethod
    def setUpClass(cls):
        cls.fixtures = carregar_fixtures()
        cls.nota = nota_da_fixture("8643.pdf", cls.fixtures)
        cls.nota["id_documento"] = "8643-abc123def456"
        cls.nota["hash_arquivo"] = "abc123def456" + "0" * 28

    def test_chave_do_registro_so_usa_chave_confirmada(self):
        self.assertEqual(chave_do_registro(self.nota), CHAVE_8643)
        invalida = dict(self.nota, chave_valida=False, chave_de_acesso=None)
        self.assertEqual(chave_do_registro(invalida),
                         "ARQ-8643-abc123def456")

    def test_procurar_registro_por_id_hash_e_caminho(self):
        dados = {CHAVE_8643: dict(self.nota, arquivo="sub/8643.pdf",
                                  caminho_relativo="sub/8643.pdf")}
        # mesmo id_documento
        self.assertEqual(procurar_registro(dados, dict(self.nota)), CHAVE_8643)
        # mesmo hash, id e caminho diferentes
        outro = dict(self.nota, id_documento="x", hash_arquivo=self.nota["hash_arquivo"],
                     arquivo="outra.pdf", caminho_relativo="outra.pdf")
        self.assertEqual(procurar_registro(dados, outro), CHAVE_8643)
        # documento realmente diferente -> nenhum registro
        novo = dict(self.nota, id_documento="z", hash_arquivo="z" * 40,
                    arquivo="z.pdf", caminho_relativo="z.pdf",
                    chave_de_acesso="9" * 44, chave_valida=True)
        self.assertIsNone(procurar_registro(dados, novo))

    def test_fundir_registro_e_idempotente(self):
        registro, alteracoes = fundir_registro(self.nota, self.nota)
        self.assertEqual(registro, self.nota)
        self.assertFalse(alteracoes)
        self.assertNotIn("campos_preservados", registro)

    def test_fundir_preserva_dado_valido_anterior(self):
        antigo = dict(self.nota, dados_adicionais="OBS ANTIGA",
                      produtos=[{"descricao_original": "PRODUTO ANTIGO"}])
        novo = dict(self.nota, dados_adicionais=None, produtos=[])
        registro, _alteracoes = fundir_registro(antigo, novo)
        self.assertEqual(registro["dados_adicionais"], "OBS ANTIGA")
        self.assertIn("dados_adicionais", registro["campos_preservados"])
        self.assertEqual(registro["produtos"], antigo["produtos"])
        self.assertTrue(registro["revisao_manual"])
        self.assertTrue(any("preservados" in a for a in registro["alertas"]))

    def test_troca_de_chave_fica_no_historico(self):
        antigo = dict(self.nota, chave_de_acesso=CHAVE_BOGUS_8647,
                      chave_valida=True)
        registro, alteracoes = fundir_registro(antigo, self.nota)
        self.assertTrue(alteracoes)
        self.assertEqual(registro["chave_de_acesso"], CHAVE_8643)
        self.assertTrue(registro["historico"])
        self.assertEqual(registro["historico"][-1]["chave_anterior"],
                         CHAVE_BOGUS_8647)


if __name__ == "__main__":
    unittest.main(verbosity=2)

# -*- coding: utf-8 -*-
"""Testes do validador fiscal (chave de acesso, numero da NF e consistencias)."""

import unittest

from core.validar_fiscal import (avaliar_chave, decompor_chave, dv_mod11,
                                 escolher_chave, montar_contexto,
                                 peso_estimado_kg, validar_consistencia,
                                 validar_dv, validar_numero_da_nota)

CHAVE_8643 = "51220723704333000601550010000086431283821809"
# chave "remendada" pelo algoritmo antigo: DV valido, mas cUF=21 (MA) enquanto
# o documento e emitido em MT (51)
BOGUS_8647 = "21220723704333000601550010000086471969573618"
BASE43_8647 = "5122072370433300060155001000008647196957361"
BASE42_8649 = "512207237043330006015500100000864910768224"


def _ctx(**kwargs):
    base = dict(cnpjs=["23.704.333/0006-01"], numero="008643", serie="1",
                data_emissao="15/07/2022", uf_emitente="MT")
    base.update(kwargs)
    return montar_contexto(**base)


def _revalidar(base43_mutada):
    """Monta uma chave de 44 digitos com o DV recalculado."""
    return base43_mutada + dv_mod11(base43_mutada)


class TestChaveModulo11(unittest.TestCase):
    def test_dv_de_chave_conhecida(self):
        self.assertEqual(dv_mod11(CHAVE_8643[:43]), "9")
        self.assertTrue(validar_dv(CHAVE_8643))
        self.assertFalse(validar_dv(CHAVE_8643[:43]))
        self.assertFalse(validar_dv(""))
        self.assertIsNone(dv_mod11("123"))

    def test_decomposicao(self):
        dec = decompor_chave(CHAVE_8643)
        self.assertEqual(dec["uf"], "MT")
        self.assertEqual(dec["cnpj"], "23704333000601")
        self.assertEqual(dec["modelo"], "55")
        self.assertEqual(dec["numero_int"], 8643)
        self.assertEqual(dec["ano"], 2022)
        self.assertEqual(dec["mes"], 7)


class TestChaveComEvidencia(unittest.TestCase):
    def test_chave_em_blocos_separados_e_validada(self):
        """Blocos espaciais do OCR devem virar uma chave fiscal única."""
        blocos = "2120 1092 6606 0401 6852 5505 0000 0337 4410 6100 3246"
        itens = [_item("CHAVEDEACESSO", x=1549.0, y=477.0),
                 _item(blocos, x=1955.0, y=529.0)]
        ctx = montar_contexto(cnpjs=["92.660.604/0168-52"], numero="33744",
                              serie="50", data_emissao="17/10/2020",
                              uf_emitente="MA")
        res = escolher_chave(itens, ctx)
        self.assertEqual(res["chave"],
                         "21201092660604016852550500000337441061003246")
        self.assertTrue(res["valida"])
        self.assertEqual(res["faixas"][0]["origem"], "rotulo-abaixo")

    def test_chave_em_varios_tokens_e_reconstruida(self):
        """Quando cada grupo vem como token, X/Y preserva a ordem."""
        grupos = "2120 1092 6606 0401 6852 5505 0000 0337 4410 6100 3246".split()
        itens = [_item("CHAVEDEACESSO", x=1549.0, y=477.0)]
        itens.extend(_item(grupo, x=1700.0 + 80.0 * i, y=529.0)
                     for i, grupo in enumerate(grupos))
        ctx = montar_contexto(cnpjs=["92.660.604/0168-52"], numero="33744",
                              serie="50", data_emissao="17/10/2020",
                              uf_emitente="MA")
        res = escolher_chave(itens, ctx)
        self.assertTrue(res["valida"])
        self.assertEqual(res["faixas"][0]["origem"], "rotulo-blocos")

    def test_chave_valida_e_confirmada(self):
        av = avaliar_chave(CHAVE_8643, _ctx())
        self.assertTrue(av["valida"])
        self.assertTrue(av["checks"]["cnpj"])
        self.assertTrue(av["checks"]["numero"])
        self.assertTrue(av["checks"]["aamm"])

    def test_dv_valido_mas_incompativel_com_a_nota(self):
        """Um DV valido NAO comprova a chave: a confirmacao cruzada decide."""
        self.assertTrue(validar_dv(BOGUS_8647))
        av = avaliar_chave(BOGUS_8647, _ctx(numero="008647",
                                            data_emissao="18/07/2022"))
        self.assertFalse(av["valida"])
        self.assertTrue(av["checks"]["dv"])
        self.assertFalse(av["checks"]["uf_emitente"])

    def test_uf_invalida_mesmo_com_dv_correto(self):
        chave = _revalidar("99" + CHAVE_8643[2:43])
        self.assertTrue(validar_dv(chave))
        av = avaliar_chave(chave, _ctx())
        self.assertFalse(av["checks"]["uf"])
        self.assertFalse(av["valida"])

    def test_modelo_diferente_de_55(self):
        base = CHAVE_8643[:20] + "57" + CHAVE_8643[22:43]
        chave = _revalidar(base)
        av = avaliar_chave(chave, _ctx())
        self.assertFalse(av["checks"]["modelo"])
        self.assertFalse(av["valida"])

    def test_chave_de_43_digitos_e_preservada_com_dv_separado(self):
        itens = [_item("CHAVEDEACESSO"), _item(BASE43_8647, x=2035.0, y=545.0)]
        res = escolher_chave(itens, _ctx(numero="008647",
                                         data_emissao="18/07/2022"))
        self.assertEqual(res["chave"], BASE43_8647)
        self.assertFalse(res["valida"])
        self.assertEqual(res["chave_reconstruida"], _revalidar(BASE43_8647))
        self.assertEqual(res["chave_dv_estimado"],
                         dv_mod11(BASE43_8647))
        self.assertIn("43 digitos lidos", res["metodo"])

    def test_chave_de_42_digitos_nao_e_inventada(self):
        itens = [_item("CHAVEDEACESSO"),
                 _item(BASE42_8649, x=2055.0, y=266.0)]
        res = escolher_chave(itens, _ctx(numero="8649",
                                         data_emissao="18/07/2022"))
        self.assertIsNone(res["chave"])
        self.assertFalse(res["valida"])
        self.assertTrue(any("nao encontrada" in a for a in res["alertas"]))

    def test_caracteres_confundidos_pelo_ocr(self):
        """O apostrofo do OCR e o digito 1: a faixa e corrigida e auditada."""
        itens = [_item("CHAVEDEACESSO 5'220723704333000601550010000086621"
                       "362784278", x=1933.0, y=203.0)]
        res = escolher_chave(itens, _ctx(numero="8662",
                                         data_emissao="20/07/2022"))
        self.assertEqual(res["chave"],
                         "51220723704333000601550010000086621362784278")
        self.assertTrue(res["valida"])
        self.assertEqual(res["confianca"], "media")

    def test_candidatos_ficam_registrados(self):
        itens = [_item("CHAVEDEACESSO"), _item(CHAVE_8643, x=2000.0, y=545.0)]
        res = escolher_chave(itens, _ctx())
        self.assertTrue(res["candidatos"])
        self.assertIn("checks", res["candidatos"][0])
        self.assertTrue(res["faixas"])


def _item(texto, x=100.0, y=100.0, pagina=1):
    return {"texto": texto, "x": x, "y": y, "pagina": pagina, "conf": 1.0}


class TestNumeroDaNota(unittest.TestCase):
    def test_zeros_a_esquerda_preservados_e_normalizados(self):
        res = validar_numero_da_nota("008643", CHAVE_8643,
                                     decompor_chave(CHAVE_8643))
        self.assertEqual(res["numero"], "008643")
        self.assertEqual(res["numero_normalizado"], 8643)
        self.assertTrue(res["confere"])

    def test_numero_divergente_da_chave(self):
        res = validar_numero_da_nota("008647", CHAVE_8643,
                                     decompor_chave(CHAVE_8643))
        self.assertFalse(res["confere"])
        self.assertTrue(res["motivos"])

    def test_numero_ausente(self):
        res = validar_numero_da_nota(None, CHAVE_8643,
                                     decompor_chave(CHAVE_8643))
        self.assertIsNone(res["numero"])
        self.assertEqual(res["numero_normalizado"], 8643)
        self.assertTrue(res["motivos"])


def _info_nota(**kwargs):
    base = {
        "chave_de_acesso": CHAVE_8643, "chave_valida": True,
        "numero_nota": "008643", "data_emissao": "15/07/2022",
        "peso_bruto": 0.0, "peso_liquido": 37000.0,
        "valor_da_nota": 215380.4, "valor_total_dos_produtos": 215380.4,
        "produtos": [{"codigo": "P015", "unidade": "TON", "quantidade": 37.0,
                      "valor_unitario": 5821.0919, "valor_total": 215380.4,
                      "descricao_original": "Fosfato Monoamonico",
                      "confianca_classificacao": "alta"}],
    }
    base.update(kwargs)
    return base


class TestConsistencias(unittest.TestCase):
    def test_peso_bruto_zero_e_sinalizado(self):
        cons = validar_consistencia(_info_nota())
        self.assertTrue(any("peso bruto = 0" in a for a in cons["alertas"]))
        self.assertEqual(cons["peso_estimado_kg"], 37000.0)

    def test_tonelada_para_kg_e_valor_derivado(self):
        """Sem peso liquido, a conversao NAO substitui o campo fiscal."""
        info = _info_nota(peso_liquido=None)
        cons = validar_consistencia(info)
        self.assertEqual(cons["peso_estimado_kg"], 37000.0)
        self.assertIsNone(info["peso_liquido"])
        self.assertTrue(any("VALOR DERIVADO" in a for a in cons["alertas"]))

    def test_quantidade_vezes_valor_unitario(self):
        info = _info_nota(produtos=[{"codigo": "P015", "unidade": "TON",
                                     "quantidade": 37.0,
                                     "valor_unitario": 5821.0919,
                                     "valor_total": 999999.0,
                                     "descricao_original": "MAP",
                                     "confianca_classificacao": "alta"}])
        cons = validar_consistencia(info)
        self.assertTrue(any("valor unitario" in a for a in cons["alertas"]))

    def test_item_duplicado(self):
        item = {"codigo": "P015", "unidade": "TON", "quantidade": 37.0,
                "valor_unitario": 5821.0919, "valor_total": 215380.4,
                "descricao_original": "MAP",
                "confianca_classificacao": "alta"}
        cons = validar_consistencia(_info_nota(produtos=[dict(item),
                                                        dict(item)]))
        self.assertTrue(any("duplicado" in a for a in cons["alertas"]))

    def test_item_sem_descricao(self):
        cons = validar_consistencia(_info_nota(produtos=[
            {"codigo": "P015", "unidade": "TON", "quantidade": 37.0,
             "valor_total": 215380.4, "descricao_original": "",
             "confianca_classificacao": "alta"}]))
        self.assertTrue(any("sem descricao" in a for a in cons["alertas"]))

    def test_soma_dos_itens_difere_do_total(self):
        info = _info_nota(produtos=[
            {"codigo": "A", "unidade": "TON", "quantidade": 1.0,
             "valor_unitario": 100.0, "valor_total": 100.0,
             "descricao_original": "A", "confianca_classificacao": "alta"},
            {"codigo": "B", "unidade": "TON", "quantidade": 1.0,
             "valor_unitario": 100.0, "valor_total": 200.0,
             "descricao_original": "B", "confianca_classificacao": "alta"}])
        cons = validar_consistencia(info)
        self.assertTrue(any("soma dos itens" in a for a in cons["alertas"]))

    def test_peso_estimado_em_kg(self):
        self.assertEqual(peso_estimado_kg([{"unidade": "TON",
                                            "quantidade": "37,0000"}]), 37000.0)
        self.assertIsNone(peso_estimado_kg([{"unidade": "KG",
                                            "quantidade": 10.0}]))


if __name__ == "__main__":
    unittest.main(verbosity=2)

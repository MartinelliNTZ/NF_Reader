# -*- coding: utf-8 -*-
"""Testes da normalizacao numerica BR (Etapa de conversao dos valores do OCR).

Cobre a convencao pt-BR ('.' milhar, ',' decimal), a recusa de textos que
juntam varias celulas do OCR e o RESGATE de valores que ficaram fora do rango
plausivel apenas por causa do separador decimal lido como ponto.
"""

import unittest

from core.normalizar_numeros import (STATUS_LIMPIO, STATUS_OK, STATUS_VACIO,
                                     _interpretar_decimal_final,
                                     normalizar_campo_valor,
                                     normalizar_campos_numericos,
                                     normalizar_numero)


class TestNormalizarNumero(unittest.TestCase):
    def test_valores_br(self):
        casos = {"215.380,40": 215380.40, "215.380.40": 215380.40,
                 "12.664.37": 12664.37, "2.152,94": 2152.94,
                 "37.000,000": 37000.0, "37,0000": 37.0, "0": 0,
                 "0,00": 0.0, "5.821,0919": 5821.0919, "1.000": 1000,
                 "20.080.000": 20080000, "1,234.56": 1234.56}
        for texto, esperado in casos.items():
            self.assertEqual(normalizar_numero(texto), esperado, texto)

    def test_textos_com_varias_celulas_nao_sao_adivinhados(self):
        # OCR colou o VALOR DO IPI + a ALIQUOTA: sem testemunha, fica None
        for texto in ("0,0017,000", "0.0017.000.00", "0.0017.00",
                      "0.0017.000.0"):
            self.assertIsNone(normalizar_numero(texto), texto)


class TestResgateDeValorForaDoRango(unittest.TestCase):
    """O OCR troca a virgula decimal por ponto: '48.000,000' -> '48.000.000'."""

    def test_peso_recuperado(self):
        val, estado, motivo = normalizar_campo_valor("48.000.000", "peso_bruto")
        self.assertEqual(val, 48000.0)
        self.assertEqual(estado, STATUS_LIMPIO)
        self.assertIn("separador decimal", motivo)

    def test_peso_normal_nao_muda(self):
        val, estado, _ = normalizar_campo_valor("37.000,000", "peso_liquido")
        self.assertEqual(val, 37000.0)
        self.assertEqual(estado, STATUS_OK)

    def test_fora_do_rango_sem_alternativa_continua_sinalizado(self):
        val, estado, _ = normalizar_campo_valor("999.999.999.999", "peso_bruto")
        self.assertIsNone(val)
        self.assertEqual(estado, "fuera_rango")

    def test_vazio(self):
        val, estado, _ = normalizar_campo_valor(None, "peso_bruto")
        self.assertIsNone(val)
        self.assertEqual(estado, STATUS_VACIO)

    def test_interpretar_decimal_final(self):
        self.assertEqual(_interpretar_decimal_final("48.000.000"), 48000.0)
        self.assertEqual(_interpretar_decimal_final("47.000.000"), 47000.0)
        self.assertEqual(_interpretar_decimal_final("48.000,000"), 48000.0)
        self.assertIsNone(_interpretar_decimal_final("1.000"))
        self.assertIsNone(_interpretar_decimal_final(None))

    def test_tonelada_ambigua_confirmada_pelo_peso_liquido(self):
        info = {
            "arquivo": "teste.pdf", "chave_de_acesso": None,
            "peso_liquido": "48.946.000", "peso_bruto": "49.020,000",
            "produtos": [{"unidade": "TO", "quantidade": "48,946",
                          "valor_unitario": "5.285.52",
                          "valor_total": "258.705.09"}],
        }
        normalizar_campos_numericos(info)
        self.assertAlmostEqual(info["produtos"][0]["quantidade"], 48.946)


if __name__ == "__main__":
    unittest.main(verbosity=2)

# -*- coding: utf-8 -*-
"""Testes da configuracao do motor de OCR (core/leitura_documento.py)."""

import unittest

from core.leitura_documento import (MAX_SIDE_LEN_PADRAO, TEXT_SCORE_PADRAO,
                                    obter_engine_ocr)


class TestMotorOcr(unittest.TestCase):
    def test_parametros_padrao_e_cache(self):
        motor = obter_engine_ocr()
        self.assertEqual(motor.max_side_len, int(MAX_SIDE_LEN_PADRAO))
        self.assertAlmostEqual(motor.text_score, TEXT_SCORE_PADRAO)
        self.assertIs(motor, obter_engine_ocr())

    def test_limite_maior_preserva_a_pagina(self):
        motor = obter_engine_ocr(max_side_len=5000, text_score=0.45)
        self.assertEqual(motor.max_side_len, 5000)
        self.assertAlmostEqual(motor.text_score, 0.45)
        self.assertIs(motor, obter_engine_ocr(max_side_len=5000,
                                              text_score=0.45))
        self.assertIsNot(motor, obter_engine_ocr(max_side_len=4000,
                                                 text_score=0.45))

    def test_padrao_antigo_do_rapidocr_e_menor(self):
        # o config.yaml do RapidOCR reduz a pagina para 2000 px; o projeto
        # passou a usar 4000 px para nao perder resolucao de um A4 a 300 dpi
        self.assertGreater(int(MAX_SIDE_LEN_PADRAO), 2000)


if __name__ == "__main__":
    unittest.main()

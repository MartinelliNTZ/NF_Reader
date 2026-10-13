# -*- coding: utf-8 -*-
"""Executa TODOS os testes do projeto (unittest puro, sem pytest).

Uso:
    python tests/run_tests.py            # todos
    python tests/run_tests.py -v         # verboso
    python tests/run_tests.py test_tabela_produtos   # um arquivo/modulo

Equivale a: python -m unittest discover -s tests -t .
"""

import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
for caminho in (RAIZ, RAIZ / "tests"):
    if str(caminho) not in sys.path:
        sys.path.insert(0, str(caminho))


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    verboso = "-v" in argv
    argv = [a for a in argv if a != "-v"]
    carregador = unittest.TestLoader()
    if argv:
        suite = unittest.TestSuite(
            carregador.loadTestsFromName(nome) for nome in argv)
    else:
        suite = carregador.discover(start_dir=str(RAIZ / "tests"),
                                    pattern="test_*.py",
                                    top_level_dir=str(RAIZ))
    resultado = unittest.TextTestRunner(verbosity=2 if verboso else 1).run(suite)
    return 0 if resultado.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())

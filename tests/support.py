"""Ajudas dos testes que valem em todos os sistemas."""
import os
import sys
import unittest

POSIX_ONLY = unittest.skipIf(sys.platform == "win32", "assume o shell, as permissoes ou os caminhos do POSIX")


def assert_mode(case, path, expected):
    """Confere as permissoes (chmod) onde elas existem. No Windows o arquivo nunca tem 600: a pasta do usuario ja o protege."""
    if os.name == "posix":
        case.assertEqual(path.stat().st_mode & 0o777, expected)

"""Os consertos do `role fix`: um modulo por problema.

Cada modulo tem uma funcao `check()` que devolve uma lista de `base.Result`. O `role doctor` mostra o que cada uma
achou, e o `role fix` roda o conserto (`Result.fix`) de cada aviso ou falha que tem um. Para somar um problema novo,
crie o modulo aqui e ponha o `check` dele em CHECKS (veja o CONTRIBUTING.md).
"""
from . import credentials

CHECKS = (credentials.check,)


def collect():
    """Os resultados de todos os consertos, na ordem de CHECKS."""
    results = []
    for check in CHECKS:
        results += check()
    return results


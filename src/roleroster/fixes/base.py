"""Tipos compartilhados do `role doctor` e do `role fix`."""

OK, WARN, FAIL = "ok", "warn", "fail"


class Result:
    """O resultado de uma verificacao: ✔ (ok), ! (aviso) ou ✖ (falha), com a dica e, se houver, o conserto.

    `fix` e uma funcao sem argumentos que conserta e devolve o que fez. Um conserto que apaga ou reescreve
    algo do usuario leva `destructive=True` e, em `plan`, as linhas que dizem o que vai mudar: o `role fix`
    mostra o plano e pergunta antes (a resposta padrao e "nao"), sem opcao de pular a pergunta.
    Um conserto que instala algo opcional (o fzf, a AWS CLI) leva `ask=True`: mostra o plano e pergunta antes,
    com "sim" de padrao, porque nada do usuario e apagado.
    """

    def __init__(self, status, text, hint="", fix=None, destructive=False, plan=(), ask=False):
        self.status, self.text, self.hint, self.fix = status, text, hint, fix
        self.destructive, self.plan = destructive, list(plan)
        self.ask = ask or destructive


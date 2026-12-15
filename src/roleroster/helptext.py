"""Ajuda do `role -h`, do `role sso -h` e do `role console -h`, e o formatador da ajuda dos subcomandos.

Com terminal, secoes como linhas de separacao e comandos em destaque (rich);
sem terminal (`role -h | less`), texto simples alinhado. A ajuda vai para o
stdout, diferente das mensagens, que vao para o stderr.

As abreviacoes do roleroster no sso e no console sao maiusculas: as minusculas sao do assume do Granted
(-r regiao, -s servico, -t terminal, -u URL...), que recebe tudo o que nao e do roleroster.
"""
import argparse
import os
import re
import sys

from . import __version__

TAGLINE = "Perfis de Switch Role do Confluence no ~/.aws/config, com o Granted."
USAGE = "role <comando> [opções]"
HELP_FLAGS = ("-h", "--help", "-help")  # o -help de um traco so: o Granted (Go) o aceita, e quem vem dele o usa
GRANTED_NOTE = "Minúsculas vão para o assume do Granted: role assume -h lista todas."

# (nome, descricao) das opcoes, para a ajuda geral e para a de cada comando
SHARED_OPTIONS = (
    ("-R, --refresh", "busca no Confluence agora, sem usar o cache"),
    ("-I, --inactives", "inclui os projetos inativos"),
    ("-S, --squads", "escolhe de quais squads listar os perfis"),
)
SSO_OPTIONS = (
    ("-N, --no-renew", "não renova as credenciais sozinho"),
    ("-U, --unset", "limpa o terminal e as credenciais"),
    ("-B, --setup", "refaz o trecho inicial do config"),
    ("-T, --status", "até quando a credencial vale"),
)

# (titulo, nota, [(nome, descricao)])
SECTIONS = (
    ("Acesso", "exigem o shell ligado com role init", (
        ("sso [termos]", "sincroniza, escolhe e assume (renova sozinho, 12 h)"),
        ("console [termos]", "sincroniza, escolhe o perfil e abre o console da AWS"),
        ("sso -", "volta ao perfil usado antes do último (vale no console)"),
        ("assume <perfil>", "o assume do Granted, neste terminal"),
    )),
    ("Opções de sso e console", "maiúsculas; as minúsculas são do Granted", SHARED_OPTIONS),
    ("Opções só do sso", "", SSO_OPTIONS),
    ("Configuração", "", (
        ("sync [-I]", "atualiza o ~/.aws/config com os perfis do Confluence"),
        ("cache-time [duração]", "de quanto em quanto tempo o sso busca no Confluence"),
        ("squads", "escolhe de quais squads listar os perfis"),
        ("setup [-a]", "refaz o trecho inicial do config (-a: todos os padrões)"),
        ("status", "até quando a credencial vale e se renova sozinha"),
        ("browser", "navegador do console e do login SSO, e como as contas abrem"),
        ("notices [on|off]", "liga ou desliga os avisos da renovação automática (vem desligado)"),
        ("preset [origem]", "mostra ou instala o preset da empresa (-u atualiza, -r remove)"),
        ("token", "troca o token do Confluence"),
        ("doctor [-f] [-o]", "confere a instalação e a configuração (-f conserta, -o testa o token)"),
        ("fix [-o]", "conserta o que o doctor achou; o que apaga algo pergunta antes"),
        ("init", "liga o roleroster no seu shell (role init -h)"),
    )),
    ("Manutenção", "", (
        ("clean-cache", "limpa a sessão, as credenciais e os logins do Granted"),
        ("clean-setup", "apaga a configuração para começar do zero com role init"),
        ("uninstall", "remove o roleroster e o que ele criou, escolhendo o quê"),
    )),
    ("Granted", "", (
        ("granted <comando>", "executa o comando do Granted (inclusive o doctor e o cache dele)"),
        ("<outro comando>", "o que não for do roleroster vai para o Granted"),
    )),
    ("Geral", "", (
        ("-h, --help", "esta ajuda (role <comando> -h: a do comando)"),
        ("-v, --version", "a versão do roleroster e a do Granted"),
        ("-F, --fix", "o mesmo que role fix"),
    )),
)

# A ajuda de `role sso -h` e `role console -h`: (uso, resumo, secoes, rodape)
COMMANDS = {
    "sso": (
        "role sso [termos] [opções]",
        "Sincroniza os perfis, escolhe um com busca e assume neste terminal. Renova sozinho por até 12 h.",
        (
            ("Opções", "", SHARED_OPTIONS + SSO_OPTIONS),
            ("Exemplos", "", (
                ("role sso acme", "busca acme e assume o perfil escolhido"),
                ("role sso -", "volta ao perfil usado antes do último"),
                ("role sso acme -R", "busca no Confluence antes de mostrar os perfis"),
                ("role sso acme -r sa-east-1", "o -r (região) vai para o assume do Granted"),
            )),
        ),
        GRANTED_NOTE,
    ),
    "console": (
        "role console [termos] [opções]",
        "Sincroniza os perfis, escolhe um com busca e abre o console da AWS no navegador (role browser escolhe como).",
        (
            ("Opções", "", SHARED_OPTIONS),
            ("Exemplos", "", (
                ("role console acme", "busca acme e abre o console do perfil escolhido"),
                ("role console -", "abre o perfil usado antes do último"),
                ("role console acme -s ec2", "o -s (serviço) vai para o assume do Granted"),
            )),
        ),
        GRANTED_NOTE,
    ),
}


def command_names():
    """Primeira palavra de cada comando documentado (para os testes)."""
    return {re.split(r"[ ,]", name)[0] for _, _, rows in SECTIONS for name, _ in rows}


def _column(sections):
    return max(len(name) for _, _, rows in sections for name, _ in rows)


def _plain_sections(sections, width):
    lines = []
    for title, note, rows in sections:
        lines += ["", f"{title}" + (f" ({note})" if note else "")]
        lines += [f"  {name.ljust(width)}  {description}" for name, description in rows]
    return lines


def render_plain():
    lines = [f"roleroster {__version__}", TAGLINE, "", f"Uso: {USAGE}"]
    lines += _plain_sections(SECTIONS, _column(SECTIONS))
    return "\n".join(lines) + "\n"


def render_command_plain(name):
    usage, summary, sections, footer = COMMANDS[name]
    lines = [f"Uso: {usage}", summary] + _plain_sections(sections, _column(sections)) + ["", footer]
    return "\n".join(lines) + "\n"


def _rich_sections(console, sections):
    from rich.rule import Rule
    from rich.table import Table
    from rich.text import Text

    width = _column(sections) + 2  # a mesma coluna em todas as secoes
    for title, note, rows in sections:
        label = Text(title, style="bold cyan")
        if note:
            label.append(f"  {note}", style="dim")
        console.print(Rule(label, style="cyan", align="left"))
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold", no_wrap=True, min_width=width)
        table.add_column()
        for name, description in rows:
            table.add_row(Text("  " + name), Text(description))
        console.print(table)
        console.print()


def render_rich(console):
    from rich.text import Text

    console.print(Text.assemble(("roleroster ", "bold"), (__version__, "bold cyan")))
    console.print(Text(TAGLINE, style="dim"))
    console.print()
    console.print(Text.assemble(("Uso  ", "dim"), (USAGE, "bold")), end="\n\n")
    _rich_sections(console, SECTIONS)


def render_command_rich(console, name):
    from rich.text import Text

    usage, summary, sections, footer = COMMANDS[name]
    console.print(Text.assemble(("Uso  ", "dim"), (usage, "bold")))
    console.print(Text(summary, style="dim"), end="\n\n")
    _rich_sections(console, sections)
    console.print(Text(footer, style="dim"))


def show(command=None):
    """A ajuda geral, ou a de `command` (sso ou console)."""
    plain = render_command_plain if command in COMMANDS else (lambda _: render_plain())
    rich = render_command_rich if command in COMMANDS else (lambda console, _: render_rich(console))
    if sys.stdout.isatty() and os.environ.get("TERM") != "dumb":
        import shutil

        from rich.console import Console

        rich(Console(highlight=False, width=min(shutil.get_terminal_size().columns, 76)), command)
    else:
        sys.stdout.write(plain(command))


# ---------------------------------------------------------------- ajuda dos subcomandos (argparse)


class HelpFormatter(argparse.HelpFormatter):
    """O formatador do argparse com os titulos em portugues ("uso:" em vez de "usage:")."""

    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, "uso: " if prefix is None else prefix)


class ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser com a ajuda em portugues, o -h/--help/-help e o erro com o prefixo do roleroster."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", HelpFormatter)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = "argumentos"
        self._optionals.title = "opções"
        self.add_argument(*HELP_FLAGS, action="help", help="mostra esta ajuda")

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: erro: {message}\n")

    def parse_args(self, args=None, namespace=None):
        """Um argumento desconhecido e apontado pelo subcomando que o recebeu (`role sync: erro: ...`), e nao pelo
        parser de cima, cujo uso lista os comandos internos."""
        parsed, extras = self.parse_known_args(args, namespace)
        if extras:
            self._command_parser(parsed).error(f"argumento desconhecido: {' '.join(extras)}")
        return parsed

    def _command_parser(self, parsed):
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                chosen = action.choices.get(getattr(parsed, action.dest, None) or "")
                if isinstance(chosen, ArgumentParser):
                    return chosen._command_parser(parsed)
        return self

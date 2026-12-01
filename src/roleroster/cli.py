"""Comando `role` (e `roleroster`): ponto de entrada da lib.

Os comandos que mudam o terminal (sso, console, assume) vivem numa funcao de
shell, ligada pelo `role init`. Aqui ficam os demais; o que nao for do
roleroster vai para o Granted, entao `role <comando do granted>` funciona.
"""
import difflib
import os
import subprocess
import sys

from . import __version__, granted, helptext, init, paths, profiles

PROFILE_COMMANDS = ("sync", "squads", "setup", "status", "browser", "notices", "token", "doctor", "preset", "cache")
INTERNAL_COMMANDS = ("session-save", "pick", "prune-exported", "open-console")  # chamados pelo script de shell
SHELL_COMMANDS = ("sso", "console", "assume")
# Comandos do Granted 0.40 (granted --help). O que estiver aqui vai direto para ele, sem sugestao de nome.
GRANTED_COMMANDS = ("browser", "settings", "completion", "token", "sso-tokens", "uninstall", "sso", "credentials",
                    "credential-process", "registry", "console", "cache", "doctor", "help", "h")
GRANTED_CACHE_SUBCOMMANDS = ("list", "clear", "help", "h")  # `role cache list` continua sendo o `granted cache list`
EXIT_USAGE = 2
GRANTED_INSTALL = "brew tap fwdcloudsec/granted && brew install fwdcloudsec/granted/granted"
WINDOWS_GRANTED_INSTALL = "role init (ele baixa o Granted para o Windows)"


def run_granted(args):
    path = granted.executable()
    if not path:
        how = WINDOWS_GRANTED_INSTALL if paths.is_windows() else GRANTED_INSTALL
        print(f"role: o Granted não está instalado. Rode `role init` para instalar ou use: {how}", file=sys.stderr)
        return 127
    if paths.is_windows():  # no Windows o execv nao substitui o processo: roda o Granted e devolve o codigo dele
        return subprocess.call([path, *args])
    os.execv(path, [path, *args])


def needs_shell(command):
    if paths.is_windows():
        reload = "abra um novo terminal do PowerShell (ou rode `. $PROFILE.CurrentUserAllHosts`)"
    else:
        reload = (
            "abra um terminal novo (ou rode `source ~/.zshrc`,\n"
            "`source ~/.bash_profile` no bash do macOS, `source ~/.config/fish/config.fish` no fish)"
        )
    print(
        f"role {command} precisa do shell do roleroster (ele altera o terminal atual).\n"
        f"Se ainda não rodou, use `role init`. Depois {reload}\n"
        f"e use `role {command}` de novo.",
        file=sys.stderr,
    )
    return EXIT_USAGE


def suggestion(command):
    """O comando conhecido mais parecido com `command` (um erro de digitacao), ou None.

    So para o que nao e comando de ninguem: um comando do Granted vai para ele, mesmo que lembre um nosso.
    """
    if command.startswith("-") or command in GRANTED_COMMANDS:
        return None
    known = sorted(set(PROFILE_COMMANDS + SHELL_COMMANDS + GRANTED_COMMANDS) | {"init", "granted", "version"})
    found = difflib.get_close_matches(command, known, n=1, cutoff=0.75)
    return found[0] if found else None


def use_utf8():
    """No Windows a saida redirecionada usa a pagina de codigo local e quebra nos simbolos (✔ ✖ ›)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if paths.is_windows():
        use_utf8()
    if not args or args[0] in ("-h", "--help", "help"):
        helptext.show()
        return 0
    command, rest = args[0], args[1:]
    try:
        refreshed = init.refresh_script()
    except OSError as error:  # pasta sem permissao de escrita: o comando segue com o script antigo
        refreshed = False
        print(f"role: não consegui atualizar o script de shell ({error.strerror or error}); rode role init.", file=sys.stderr)
    if refreshed and not (command == "init" and os.environ.get(init.LOADED_VAR)):
        print("role: script de shell atualizado; abra um terminal novo para usar a versão nova.", file=sys.stderr)
    if command in ("-V", "--version", "version"):
        print(f"roleroster {__version__}")
        return 0
    if command == "cache" and rest and rest[0] in GRANTED_CACHE_SUBCOMMANDS:
        return run_granted(args)
    if command in PROFILE_COMMANDS + INTERNAL_COMMANDS:
        return profiles.main(args)
    if command == "init":
        return init.main(rest)
    if command in SHELL_COMMANDS:
        return needs_shell(command)
    if command == "granted":
        return run_granted(rest)
    close = suggestion(command)
    if close:
        print(f"role: comando desconhecido: {command}. Você quis dizer role {close}? (role -h lista os comandos)",
              file=sys.stderr)
        return EXIT_USAGE
    return run_granted(args)

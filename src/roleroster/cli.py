"""Comando `role` (e `roleroster`): ponto de entrada da lib.

Os comandos que mudam o terminal (sso, console, assume) vivem numa funcao de
shell, ligada pelo `role init`. Aqui ficam os demais; o que nao for do
roleroster vai para o Granted, entao `role <comando do granted>` funciona.
"""
import difflib
import os
import subprocess
import sys

from . import __version__, doctor, granted, helptext, init, paths, profiles, synccache

PROFILE_COMMANDS = ("sync", "squads", "setup", "status", "browser", "notices", "token", "doctor", "preset", "cache-time",
                    "uninstall", "clean-setup", "clean-cache", "fix")
INTERNAL_COMMANDS = ("session-save", "pick", "prune-exported", "open-console")  # chamados pelo script de shell
SHELL_COMMANDS = ("sso", "console", "assume")
# Comandos do Granted 0.40 (granted --help). O que estiver aqui vai direto para ele, sem sugestao de nome.
# O `uninstall` e o `browser` sao do roleroster (o do Granted: role granted uninstall / role granted browser).
GRANTED_COMMANDS = ("browser", "settings", "completion", "token", "sso-tokens", "uninstall", "sso", "credentials",
                    "credential-process", "registry", "console", "cache", "doctor", "help", "h")
# Todas as grafias de ajuda e de versao sao do roleroster. O Granted (Go) aceita -help e -version com um traco so,
# e sem isto `role -help` e `role -v` mostrariam a ajuda e a versao dele. As do Granted: role granted -h / -v.
HELP_ARGS = ("-h", "--help", "-help", "help", "h", "-?")
VERSION_ARGS = ("-v", "-V", "--version", "-version", "version")
FIX_ARGS = ("-F", "--fix")  # o mesmo que `role fix`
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


def show_help(topic=None):
    """A ajuda geral, a do sso e do console, ou a de um subcomando (`role help sync` e o mesmo que `role sync -h`)."""
    if topic in PROFILE_COMMANDS:
        return profiles.main([topic, "-h"])
    if topic == "init":
        return init.main(["-h"])
    helptext.show(topic if topic in helptext.COMMANDS else None)
    return 0


def show_version():
    """A versao do roleroster e, na linha de baixo, a do Granted (o que se pede num relato de problema)."""
    print(f"roleroster {__version__}")
    if not granted.executable():
        print("Granted não instalado (role init instala)")
    else:
        print(f"Granted {doctor.granted_version() or '(versão não identificada)'}")
    return 0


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
    if not args or args[0] in HELP_ARGS:
        return show_help(args[1] if len(args) > 1 else None)
    command, rest = args[0], args[1:]
    try:
        refreshed = init.refresh_script()
    except OSError as error:  # pasta sem permissao de escrita: o comando segue com o script antigo
        refreshed = False
        print(f"role: não consegui atualizar o script de shell ({error.strerror or error}); rode role init.", file=sys.stderr)
    if refreshed and not (command == "init" and os.environ.get(init.LOADED_VAR)):
        print("role: script de shell atualizado; abra um terminal novo para usar a versão nova.", file=sys.stderr)
    if command in VERSION_ARGS:
        return show_version()
    if command in FIX_ARGS:
        return profiles.main(["fix", *rest])
    if command == "cache" and rest and synccache.parse_duration(rest[0]) is not None:
        return profiles.main(["cache-time", *rest])  # `role cache 1h` da 1.3.0; sem duracao, o cache e o do Granted
    if command in PROFILE_COMMANDS + INTERNAL_COMMANDS:
        return profiles.main(args)
    if command == "init":
        return init.main(rest)
    if command in helptext.COMMANDS and any(arg in helptext.HELP_FLAGS for arg in rest):
        return show_help(command)  # a ajuda do role sso e do role console nao precisa do shell
    if command in SHELL_COMMANDS:
        return needs_shell(command)
    if command == "granted":
        return run_granted(rest)
    if command.startswith("--") and command[2:] in PROFILE_COMMANDS:  # role --clean-setup: e um comando, nao uma flag
        print(f"role: {command} é um comando, sem os traços: role {command[2:]}", file=sys.stderr)
        return EXIT_USAGE
    close = suggestion(command)
    if close:
        print(f"role: comando desconhecido: {command}. Você quis dizer role {close}? (role -h lista os comandos)",
              file=sys.stderr)
        return EXIT_USAGE
    return run_granted(args)

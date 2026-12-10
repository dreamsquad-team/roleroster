"""`role init`: liga o roleroster no shell (e desliga com --uninstall).

Copia o script de shell para a pasta do roleroster e grava no rc do shell um
bloco com marcadores. Rodar de novo atualiza o bloco, sem duplicar; o resto do
rc nunca e alterado. Os comandos ficam sempre atras do prefixo (`role sso`, `role console`):
nao ha atalhos soltos, para nao colidir com outros programas.

Shells: zsh, bash, fish e PowerShell (Windows PowerShell 5.1 e PowerShell 7, no Windows, no macOS e no Linux).
O PowerShell usa o perfil `CurrentUserAllHosts` de cada edicao instalada, entao o terminal do Windows, o do
VS Code e o ISE carregam o mesmo script.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

from . import awscli_install, fzf_install, granted_install, helptext, onboarding, paths, preset, ui
from .granted_install import tilde

BEGIN = "# >>> roleroster (gerado por `role init`, nao edite) >>>"
END = "# <<< roleroster <<<"
SCRIPT_NAME = "roleroster.sh"  # o mesmo arquivo para zsh e bash
FISH_SCRIPT_NAME = "roleroster.fish"  # o fish tem sintaxe propria: arquivo a parte
POWERSHELL_SCRIPT_NAME = "roleroster.ps1"  # o PowerShell tambem
LEGACY_SCRIPT_NAME = "roleroster.zsh"  # nome das versoes antigas; vira um atalho para o novo
SHELLS = ("zsh", "bash", "fish", "powershell")
SHELL_ALIASES = {"pwsh": "powershell", "pwsh.exe": "powershell", "powershell.exe": "powershell"}
LOADED_VAR = "ROLEROSTER_SHELL_LOADED"  # a funcao `role` do shell poe isto ao chamar `role init`
POLICY_TIMEOUT = 30


def script_name(shell):
    return {"fish": FISH_SCRIPT_NAME, "powershell": POWERSHELL_SCRIPT_NAME}.get(shell, SCRIPT_NAME)


def script_encoding(shell):
    """O Windows PowerShell 5.1 le arquivo sem BOM como ANSI e estraga os acentos: o .ps1 leva BOM."""
    return "utf-8-sig" if shell == "powershell" else "utf-8"


def detect_shell():
    if paths.is_windows():
        return "powershell"  # o unico shell suportado no Windows
    name = Path(os.environ.get("SHELL", "")).name
    return SHELL_ALIASES.get(name, name)


# ---------------------------------------------------------------- arquivos de configuracao (rc)


def powershell_executables():
    """Os PowerShell instalados: o Windows PowerShell 5.1 (so no Windows) e o PowerShell 7 (pwsh)."""
    names = ("powershell", "pwsh") if paths.is_windows() else ("pwsh",)
    return [found for found in (shutil.which(name) for name in names) if found]


def _powershell_profile(executable):
    """Pergunta ao proprio PowerShell onde fica o perfil (a pasta Documentos pode estar no OneDrive)."""
    try:
        done = subprocess.run(
            [executable, "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $PROFILE.CurrentUserAllHosts"],
            **paths.CAPTURE_TEXT, timeout=POLICY_TIMEOUT, stdin=subprocess.DEVNULL, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    answer = done.stdout.strip().splitlines()[-1].strip() if done.returncode == 0 and done.stdout.strip() else ""
    return Path(answer) if answer else None


def _default_powershell_profile(executable):
    if paths.is_windows():
        edition = "WindowsPowerShell" if Path(executable or "").stem.lower() == "powershell" else "PowerShell"
        return Path.home() / "Documents" / edition / "profile.ps1"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "powershell" / "profile.ps1"


def powershell_profiles():
    """Perfis `CurrentUserAllHosts` de cada PowerShell instalado (sem repetir). Sem nenhum, o caminho padrao."""
    profiles = []
    for executable in powershell_executables() or [None]:
        profile = (_powershell_profile(executable) if executable else None) or _default_powershell_profile(executable)
        if profile not in profiles:
            profiles.append(profile)
    return profiles


def rc_path(shell):
    """Arquivo que o shell le ao abrir um terminal. No macOS o Terminal abre shells de login,
    que leem o .bash_profile; no Linux o bash interativo le o .bashrc."""
    if shell == "zsh":
        return Path(os.environ.get("ZDOTDIR") or Path.home()) / ".zshrc"
    if shell == "bash":
        return Path.home() / (".bash_profile" if sys.platform == "darwin" else ".bashrc")
    if shell == "fish":
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "fish" / "config.fish"
    if shell == "powershell":
        return powershell_profiles()[0]
    raise ValueError(shell)


def rc_paths(shell):
    """Todos os arquivos que o `role init` grava para o shell: um, ou um por PowerShell instalado."""
    return powershell_profiles() if shell == "powershell" else [rc_path(shell)]


def _quote(text, shell):
    return "'" + text.replace("'", "''") + "'" if shell == "powershell" else f'"{text}"'


def render_block(script, home=None, shell="zsh"):
    lines = [BEGIN]
    if home:
        if shell == "fish":
            lines.append(f'set -gx ROLEROSTER_HOME "{home}"')
        elif shell == "powershell":
            lines.append(f"$env:ROLEROSTER_HOME = {_quote(str(home), shell)}")
        else:
            lines.append(f'export ROLEROSTER_HOME="{home}"')
    lines.append(f". {_quote(str(script), shell)}" if shell == "powershell" else f'source "{script}"')
    lines.append(END)
    return "\n".join(lines) + "\n"


def split_block(text):
    """Devolve (antes, depois) do bloco do roleroster; depois e None se nao ha bloco."""
    start = text.find(BEGIN)
    end = text.find(END, start + 1) if start != -1 else -1
    if start == -1 or end == -1:
        return text, None
    after = text[end + len(END):]
    return text[:start], after[1:] if after.startswith("\n") else after


def apply_block(text, block):
    before, after = split_block(text)
    if after is None:
        separator = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        return text + separator + block
    return before + block + after


def remove_block(text):
    before, after = split_block(text)
    if after is None:
        return text
    return before.rstrip("\n") + ("\n" if before.strip() else "") + after.lstrip("\n")


def read_rc(path, shell="zsh"):
    """Texto do rc ('' se nao existe). O do PowerShell pode ter BOM ou estar em ANSI (cp1252)."""
    if not path.exists():
        return ""
    if shell != "powershell":
        return path.read_text(encoding="utf-8")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n")  # o Python volta a gravar \n como \r\n no Windows: sem isto cada init somaria um \r


def write_text(path, text, encoding="utf-8"):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "w", encoding=encoding) as handle:
        handle.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


# ---------------------------------------------------------------- o script de shell


def packaged_script(shell="zsh"):
    return resources.files("roleroster").joinpath("shell", script_name(shell)).read_text(encoding="utf-8")


def legacy_shim():
    """O rc de quem instalou antes aponta para roleroster.zsh: esse arquivo passa a so ler o novo."""
    return f'# atalho das versoes antigas: o script agora e o roleroster.sh\nsource "{paths.shell_dir() / SCRIPT_NAME}"\n'


def _read_script(path, shell):
    return path.read_text(encoding=script_encoding(shell))


def _write_script(path, text, shell):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=script_encoding(shell))


def install_script(shell="zsh"):
    target = paths.shell_dir() / script_name(shell)
    _write_script(target, packaged_script(shell), shell)
    if shell in ("fish", "powershell"):
        return target
    legacy = paths.shell_dir() / LEGACY_SCRIPT_NAME
    if legacy.exists():
        legacy.write_text(legacy_shim(), encoding="utf-8")
    return target


def refresh_script():
    """Depois de um upgrade da lib, atualiza o script copiado (so se o `role init` ja foi feito)."""
    shell_dir = paths.shell_dir()
    target, legacy = shell_dir / SCRIPT_NAME, shell_dir / LEGACY_SCRIPT_NAME
    changed = False
    for other in ("fish", "powershell"):  # cada um tem o proprio arquivo, que so existe se o init o gravou
        copy = shell_dir / script_name(other)
        if copy.exists() and _read_script(copy, other) != packaged_script(other):
            _write_script(copy, packaged_script(other), other)
            changed = True
    if not target.exists() and not legacy.exists():
        return changed
    if not target.exists() or target.read_text(encoding="utf-8") != packaged_script():
        target.write_text(packaged_script(), encoding="utf-8")
        changed = True
    if legacy.exists() and legacy.read_text(encoding="utf-8") != legacy_shim():
        legacy.write_text(legacy_shim(), encoding="utf-8")
        changed = True
    return changed


# ---------------------------------------------------------------- politica de execucao (Windows PowerShell)


def execution_policy(executable):
    """Politica efetiva de scripts deste PowerShell ('' se nao deu para saber)."""
    try:
        done = subprocess.run(
            [executable, "-NoProfile", "-NonInteractive", "-Command", "Get-ExecutionPolicy"],
            **paths.CAPTURE_TEXT, timeout=POLICY_TIMEOUT, stdin=subprocess.DEVNULL, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip().splitlines()[-1].strip() if done.returncode == 0 and done.stdout.strip() else ""


def blocked_executables():
    """PowerShell em que o perfil nao carrega: a politica `Restricted` (padrao do Windows PowerShell 5.1) nao roda scripts."""
    if not paths.is_windows():
        return []
    return [exe for exe in powershell_executables() if execution_policy(exe) == "Restricted"]


def allow_local_scripts(executable):
    """RemoteSigned so para o usuario atual: roda os scripts locais e continua exigindo assinatura nos baixados."""
    command = "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force"
    try:
        subprocess.run([executable, "-NoProfile", "-NonInteractive", "-Command", command],
                       **paths.CAPTURE_TEXT, timeout=POLICY_TIMEOUT, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return execution_policy(executable) != "Restricted"


def offer_execution_policy(console, assume_yes=False):
    """Pergunta e libera os scripts locais no PowerShell que os bloqueia. Devolve True se nada ficou bloqueado."""
    blocked = blocked_executables()
    if not blocked:
        return True
    names = ", ".join(Path(exe).stem for exe in blocked)
    console.warn(f"O PowerShell ({names}) bloqueia scripts (política Restricted), e o perfil com o role não carregaria.")
    console.note("Correção: Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned (só para o seu usuário).")
    if not assume_yes:
        if not console.interactive():
            console.note("Sem terminal para perguntar. Rode o comando acima no PowerShell, ou role init --yes.")
            return False
        if not console.confirm("Liberar os scripts locais para o seu usuário?"):
            console.note("Sem isso o role não carrega no PowerShell. Rode o comando acima quando quiser.")
            return False
    unresolved = [exe for exe in blocked if not allow_local_scripts(exe)]
    if unresolved:
        console.fail("Não consegui liberar: uma regra da sua organização provavelmente controla a política. Peça ao TI.")
        return False
    console.ok("Scripts locais liberados para o seu usuário (RemoteSigned)")
    return True


# ---------------------------------------------------------------- comando


def build_parser():
    parser = helptext.ArgumentParser(prog="role init", description="Liga o roleroster no shell (e desliga com --uninstall).")
    parser.add_argument("-s", "--shell", choices=SHELLS, metavar="shell",
                        help="zsh, bash, fish ou powershell (padrão: o shell atual, $SHELL)")
    parser.add_argument(
        "-r", "--rc", metavar="arquivo",
        help="arquivo de configuração do shell (padrão: ~/.zshrc, ~/.bash_profile no macOS, ~/.bashrc no Linux "
             "ou o perfil do PowerShell)",
    )
    parser.add_argument("-p", "--preset", metavar="origem",
                        help="instala antes o preset da empresa (caminho, URL https ou repo.git#arquivo)")
    parser.add_argument(
        "-y", "--yes", action="store_true", help="aceita as confirmações sem perguntar (preset e instalação do Granted)"
    )
    parser.add_argument("--fzf", dest="fzf", action="store_true", default=None,
                        help="instala o fzf (opcional, melhora a busca de perfis) sem perguntar")
    parser.add_argument("--no-fzf", dest="fzf", action="store_false", help="não oferece a instalação do fzf")
    parser.add_argument("--aws-cli", dest="aws_cli", action="store_true", default=None,
                        help="instala a AWS CLI (opcional) sem perguntar")
    parser.add_argument("--no-aws-cli", dest="aws_cli", action="store_false", help="não oferece a instalação da AWS CLI")
    parser.add_argument("-u", "--uninstall", action="store_true", help="remove o bloco do rc e o script copiado")
    parser.add_argument("-n", "--dry-run", action="store_true", help="mostra o bloco sem gravar nada")
    return parser


def main(argv):
    """O `role init`. Cancelado no meio (Ctrl-C), nao grava o preset nem o bloco do shell.

    O Granted e a AWS CLI, se a pessoa aceitou instalar antes de cancelar, continuam instalados: sao programas,
    nao configuracao, e instalar de novo nao muda nada.
    """
    try:
        return _main(argv)
    except (KeyboardInterrupt, EOFError):
        print("\nrole init: cancelado. O preset e o shell ficaram como estavam.", file=sys.stderr)
        return 130


def _main(argv):
    args = build_parser().parse_args(argv)
    shell = args.shell or detect_shell()
    if shell not in SHELLS:
        print(f"role init: shell '{shell}' ainda não é suportado (suportados: {', '.join(SHELLS)}).", file=sys.stderr)
        return 2
    if paths.is_windows() and shell != "powershell":
        print("role init: no Windows o roleroster funciona no PowerShell (use role init --shell powershell).", file=sys.stderr)
        return 2
    rcs = [Path(args.rc).expanduser()] if args.rc else rc_paths(shell)

    change = None  # o preset aceito, gravado so no fim
    if args.preset and not args.uninstall and not args.dry_run:
        try:
            change = preset.prepare(ui.make_console(), args.preset, assume_yes=args.yes)
        except preset.PresetError as error:
            print(f"role init: {error}", file=sys.stderr)
            return 1
        if change is None:
            print("role init: nada foi feito.", file=sys.stderr)
            return 1

    if args.uninstall:
        return uninstall(args, rcs, shell)

    if not args.dry_run:
        console = ui.make_console()
        granted_install.offer(console, assume_yes=args.yes)
        fzf_install.offer(console, choice=args.fzf)
        awscli_install.offer(console, choice=args.aws_cli)
        if shell == "powershell":
            offer_execution_policy(console, assume_yes=args.yes)

    script = paths.shell_dir() / script_name(shell)
    explicit_home = paths.home() if os.environ.get("ROLEROSTER_HOME") else None
    block = render_block(script, explicit_home, shell)
    if args.dry_run:
        for rc in rcs:
            print(f"# {rc}\n{block}", end="")
        return 0
    changes = []
    for rc in rcs:
        text = read_rc(rc, shell)
        new_text = apply_block(text, block)
        if new_text != text:
            changes.append((rc, new_text))
    install_script(shell)
    for rc, new_text in changes:
        write_text(rc, new_text, script_encoding(shell))
    written = [rc for rc, _ in changes]
    if change is not None:
        console = ui.make_console()
        preset.apply(console, change)
        if not change.unchanged:
            onboarding.warn_preset_conflicts(console, change.parsed["values"], change.source)
    names = ", ".join(tilde(rc) for rc in rcs)
    if not written:
        print(f"role init: {names} já estava em dia.")
        return 0
    done = ", ".join(tilde(rc) for rc in written)
    if os.environ.get(LOADED_VAR):
        print(f"role init: bloco gravado em {done}.")  # a funcao `role` recarrega o script neste terminal
    else:
        print(f"role init: bloco gravado em {done}. Abra um terminal novo para usar o role.")
    return 0


def uninstall(args, rcs, shell="zsh"):
    changed = []
    for rc in rcs:
        text = read_rc(rc, shell)
        new_text = remove_block(text)
        if new_text != text:
            changed.append((rc, new_text))
    if args.dry_run:
        print("role init: o bloco seria removido." if changed else "role init: não há bloco para remover.")
        return 0
    for rc, new_text in changed:
        write_text(rc, new_text, script_encoding(shell))
    names = ", ".join(str(rc) for rc in rcs)
    if used_by_another_rc(rcs[0], shell):
        print(f"role init: roleroster removido de {names}. O script continua, porque outro shell seu ainda o usa.")
        return 0
    if shell in ("fish", "powershell"):
        files = (script_name(shell),)
    else:
        files = (SCRIPT_NAME, LEGACY_SCRIPT_NAME)
    for name in files:
        (paths.shell_dir() / name).unlink(missing_ok=True)
    for folder in (paths.shell_dir(), paths.home()):
        try:
            folder.rmdir()  # so some se ficou vazia: o .env e o estado nunca sao apagados aqui
        except OSError:
            break
    print(f"role init: roleroster removido de {names}. O .env e o estado em {paths.home()} ficaram.")
    return 0


def used_by_another_rc(current_rc, current_shell="zsh"):
    """O script e um so para zsh e bash: nao apaga se o rc do outro shell ainda tem o bloco.
    O fish e o PowerShell tem o proprio script, que nenhum outro shell usa."""
    if current_shell in ("fish", "powershell"):
        return False
    for shell in ("zsh", "bash"):
        other = rc_path(shell)
        if other != current_rc and other.exists() and BEGIN in other.read_text(encoding="utf-8"):
            return True
    return False

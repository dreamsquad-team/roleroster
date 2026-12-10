"""Remove o que o roleroster criou: `role uninstall`, `role clean-setup` e `role clean-cache`.

  uninstall    pergunta o que remover (a configuracao, o token, o shell, os arquivos da AWS, os logins guardados
               pelo Granted, o Granted, a AWS CLI e o proprio pacote) e remove
  clean-setup  apaga a configuracao inteira para comecar do zero com `role init`; o pacote, o Granted e a AWS CLI ficam
  clean-cache  limpa a sessao compartilhada, as credenciais exportadas, o cache do sync e os logins guardados pelo
               Granted, para o proximo `role sso` pedir o login de novo; a configuracao fica

O config da AWS do roleroster (config_roleroster) sai inteiro, inclusive os perfis escritos a mao na secao MANUAL:
pode ser justamente ele a causa do problema. Um config que nao e so do roleroster (o ~/.aws/config, ou outro caminho
escolhido no onboarding) vai para um backup ao lado, que nenhuma ferramenta le. De um arquivo de credenciais que nao
e so do roleroster saem so as credenciais `-exported`, as unicas que o Granted grava nele a pedido do roleroster.
"""
import datetime
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import (
    awscli_install,
    confluence,
    fzf_install,
    granted,
    granted_install,
    init,
    onboarding,
    paths,
    preset,
    synccache,
    vault,
)

HOME_ENTRIES = (".env", "preset.toml", "preset.source", "state", "browser")  # a pasta shell/ e da integracao com o shell
SESSION_STATE = ("session", "current_profile", "renew.lock")
GRANTED_CACHES = (["sso-tokens", "clear", "--all"], ["cache", "clear", "--all"])
COMMAND_TIMEOUT = 120
EXPORTED_RE = re.compile(r"^\s*\[(.+-exported)\]\s*$", re.MULTILINE)
tilde = onboarding.tilde


class Action:
    """Uma coisa a remover. `run` remove e devolve o texto do que fez (ou levanta); `details` explica antes."""

    def __init__(self, key, label, hint, details, run, checked=True):
        self.key, self.label, self.hint, self.details, self.run, self.checked = key, label, hint, details, run, checked


# ---------------------------------------------------------------- remocao de arquivos


def _writable_and_retry(func, path, *_):
    os.chmod(path, stat.S_IWRITE)  # no Windows, arquivo somente leitura (perfil de navegador) nao sai sem isto
    func(path)


def remove(path):
    """Apaga um arquivo, um link ou uma pasta inteira. Nao existir nao e erro."""
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_writable_and_retry)
        else:
            shutil.rmtree(path, onerror=_writable_and_retry)
    else:
        path.unlink(missing_ok=True)


def remove_if_empty(*folders):
    for folder in folders:
        try:
            Path(folder).rmdir()
        except OSError:
            return


def run_quiet(command):
    """Roda um comando sem terminal. Levanta RuntimeError com o fim da saida se ele falhar."""
    try:
        done = subprocess.run(command, **paths.CAPTURE_TEXT, stdin=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"`{' '.join(command)}` não rodou: {error}") from None
    if done.returncode:
        tail = " ".join((done.stderr or done.stdout).strip().splitlines()[-2:])
        raise RuntimeError(f"`{' '.join(command)}` falhou{': ' + tail if tail else ''}")
    return done


# ---------------------------------------------------------------- o que existe para remover


def home_action():
    """A pasta do roleroster: .env, preset, estado, cache do sync e as janelas visitantes."""
    home = paths.home()
    found = [home / name for name in HOME_ENTRIES if (home / name).exists()]
    if not found:
        return None

    def run():
        for entry in found:
            remove(entry)
        return f"Configuração do roleroster removida de {tilde(home)}"

    names = ", ".join(entry.name for entry in found)
    return Action("home", "Configuração do roleroster", tilde(home), [f"{tilde(home)}: {names}"], run)


def token_action():
    if not vault.get_token():
        return None  # sem cofre, o token esta no .env, que sai com a configuracao

    def run():
        if not vault.delete_token():
            raise RuntimeError(f"o {vault.name()} não deixou apagar o token")
        return f"Token do Confluence apagado do {vault.name()}"

    return Action("token", "Token do Confluence", vault.name(), [f"o token do Confluence no {vault.name()}"], run)


def rc_files():
    """[(arquivo, shell)] dos arquivos de configuracao do shell que tem o bloco do `role init`."""
    candidates = [(init.rc_path("zsh"), "zsh"), (Path.home() / ".bashrc", "bash"), (Path.home() / ".bash_profile", "bash"),
                  (init.rc_path("fish"), "fish"), *((rc, "powershell") for rc in init.powershell_profiles())]
    found, seen = [], set()
    for rc, shell in candidates:
        if rc in seen or not rc.is_file():
            continue
        seen.add(rc)
        if init.BEGIN in init.read_rc(rc, shell):
            found.append((rc, shell))
    return found


def shell_action():
    found = rc_files()
    script_dir = paths.shell_dir()
    if not found and not script_dir.exists():
        return None

    def run():
        for rc, shell in found:
            init.write_text(rc, init.remove_block(init.read_rc(rc, shell)), init.script_encoding(shell))
        remove(script_dir)
        where = ", ".join(tilde(rc) for rc, _ in found) or "nenhum arquivo do shell"
        return f"Integração com o shell removida ({where})"

    hint = ", ".join(tilde(rc) for rc, _ in found) or tilde(script_dir)
    details = [f"{tilde(rc)}: o bloco do role init" for rc, _ in found] + [f"{tilde(script_dir)}: o script do shell"]
    return Action("shell", "Integração com o shell", hint, details, run)


def aws_files(env):
    """(config, credenciais) que o roleroster usa: os do .env ou, sem eles, os proprios do roleroster, se existirem."""
    aws = onboarding.aws_dir()
    config = env.get("AWS_CONFIG_FILE") or (aws / onboarding.ISOLATED_CONFIG)
    credentials = env.get("AWS_SHARED_CREDENTIALS_FILE") or (aws / onboarding.ISOLATED_CREDENTIALS)
    return Path(config).expanduser(), Path(credentials).expanduser()


def exported_count(path):
    try:
        return len(EXPORTED_RE.findall(path.read_text(encoding="utf-8")))
    except OSError:
        return 0


def exported_label(path):
    count = exported_count(path)
    return f"{count} credencial exportada" if count == 1 else f"{count} credenciais exportadas"


def prune_exported(path):
    from . import profiles  # o profiles importa este modulo

    profiles.write_private(path, profiles.prune_exported(path.read_text(encoding="utf-8"), ""))


def backup_path(path, now=None):
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    return path.with_name(f"{path.name}.roleroster-{stamp}.bak")


def aws_steps(env):
    """[(texto, funcao)] para os arquivos da AWS do roleroster (uninstall e clean-setup)."""
    config, credentials = aws_files(env)
    steps = []
    if config.is_file():
        if config.name == onboarding.ISOLATED_CONFIG:
            steps.append((f"{tilde(config)}: apagado inteiro, inclusive os perfis escritos à mão (seção MANUAL)",
                          lambda: remove(config)))
        else:
            backup = backup_path(config)
            steps.append((f"{tilde(config)}: vai inteiro para {backup.name} (nenhuma ferramenta lê esse arquivo)",
                          lambda: os.replace(config, backup)))
    if credentials.is_file():
        if credentials.name == onboarding.ISOLATED_CREDENTIALS:
            steps.append((f"{tilde(credentials)}: apagado (só tem as credenciais temporárias exportadas)",
                          lambda: remove(credentials)))
        elif exported_count(credentials):
            steps.append((f"{tilde(credentials)}: saem {exported_label(credentials)} (-exported); o resto fica",
                          lambda: prune_exported(credentials)))
    return steps


def aws_action(env):
    steps = aws_steps(env)
    if not steps:
        return None

    def run():
        for _, step in steps:
            step()
        return "Arquivos da AWS do roleroster removidos"

    config, _ = aws_files(env)
    return Action("aws", "Arquivos da AWS", tilde(config), [text for text, _ in steps], run)


def granted_cache_action():
    if not granted.executable():
        return None

    def run():
        for args in GRANTED_CACHES:
            run_quiet([granted.executable(), *args])
        return "Logins guardados pelo Granted limpos (tokens SSO e credenciais em cache)"

    details = ["os tokens SSO e as credenciais em cache do Granted (o próximo login abre o navegador)"]
    return Action("granted-cache", "Logins guardados pelo Granted", "tokens SSO e credenciais", details, run)


def _brew_owns(path):
    return "Cellar" in Path(os.path.realpath(path)).parts


def granted_program_action(notes):
    executable = granted.executable()
    if not executable:
        return None
    config_dir = granted.config_path().parent
    if _brew_owns(executable):
        how, details = "brew uninstall granted", ["brew uninstall granted"]

        def uninstall():
            run_quiet(["brew", "uninstall", "granted"])
    elif Path(executable).resolve().parent == paths.local_bin().resolve():
        names = granted_install.WINDOWS_FILES if paths.is_windows() else (*granted_install.FILES, "assumego")
        files = [paths.local_bin() / name for name in names if (paths.local_bin() / name).exists()]
        how = tilde(paths.local_bin())
        details = [f"{tilde(paths.local_bin())}: {', '.join(f.name for f in files)}"]

        def uninstall():
            for path in files:
                remove(path)
            if paths.is_windows():
                remove_if_empty(paths.local_bin(), paths.local_bin().parent)
    else:
        notes.append(f"O Granted em {tilde(executable)} veio de fora do roleroster: remova pelo gerenciador que o instalou.")
        return None

    def run():
        uninstall()
        remove(config_dir)
        return f"Granted removido ({how}) com a configuração dele ({tilde(config_dir)})"

    return Action("granted", "Granted", how, [*details, f"{tilde(config_dir)}: a configuração do Granted"], run,
                  checked=False)


def awscli_program_action(notes):
    executable = awscli_install.executable()
    if not executable:
        return None
    local = awscli_install.install_dir()
    if _brew_owns(executable):
        command = ["brew", "uninstall", "awscli"]
    elif paths.is_windows() and Path(executable) == awscli_install.windows_install_path() and shutil.which("winget"):
        command = ["winget", "uninstall", "-e", "--id", awscli_install.WINGET_ID, "--silent"]
    elif local.is_dir() and local.resolve() in Path(os.path.realpath(executable)).parents:
        links = [granted_install.bin_dir() / name for name in ("aws", "aws_completer")]

        def run():
            remove(local)
            for link in links:
                if link.is_symlink():
                    link.unlink()
            return f"AWS CLI removida de {tilde(local)}"

        details = [f"{tilde(local)} e os links aws e aws_completer em {tilde(granted_install.bin_dir())}"]
        return Action("awscli", "AWS CLI", tilde(local), details, run, checked=False)
    else:
        notes.append(f"A AWS CLI em {tilde(executable)} veio de fora do roleroster: remova pelo gerenciador que a instalou.")
        return None

    def run_command():
        run_quiet(command)
        return f"AWS CLI removida ({' '.join(command[:3])})"

    return Action("awscli", "AWS CLI", " ".join(command[:3]), [" ".join(command)], run_command, checked=False)


def fzf_program_action():
    """O fzf que o `role init` ou o `role fix` copiou para a pasta de programas. Um fzf de outra origem nao e nosso."""
    local = granted_install.bin_dir() / fzf_install.binary_name()
    if not local.is_file():
        return None

    def run():
        local.unlink()
        return f"fzf removido de {tilde(local.parent)}"

    return Action("fzf", "fzf", tilde(local), [tilde(local)], run, checked=False)


def package_command():
    """O comando que remove o pacote, pelo gerenciador que o instalou (pipx ou uv). None se nao deu para saber."""
    parts = [part.lower() for part in Path(sys.prefix).parts]
    if "pipx" in parts and "venvs" in parts:
        return ["pipx", "uninstall", "roleroster"]
    if "uv" in parts and "tools" in parts:
        return ["uv", "tool", "uninstall", "roleroster"]
    return None


def package_action(notes):
    command = package_command()
    if command is None:
        notes.append(f"O pacote está em {tilde(sys.prefix)}: remova-o pelo gerenciador que o instalou (veja o README, Remover).")
        return None
    text = " ".join(command)
    return Action("package", "Pacote roleroster", text, [f"{text} (por último)"], None)


# ---------------------------------------------------------------- execucao


def show_plan(console, title, actions, keeps=()):
    console.say("")
    console.warn(title)
    for action in actions:
        for line in action.details:
            console.note(line)
    for line in keeps:
        console.note(line)


def run_all(console, actions):
    """Roda cada remocao e mostra o resultado. Uma falha nao impede as outras. Devolve quantas falharam."""
    failed = 0
    for action in actions:
        if action.run is None:
            continue
        try:
            console.ok(action.run())
        except Exception as error:  # cada remocao e independente: mostra e segue
            failed += 1
            console.fail(f"{action.label}: {error}")
    remove_if_empty(paths.home())
    return failed


def finish_package(console, command):
    """Remove o pacote por ultimo. No macOS e no Linux o pipx (ou o uv) toma o lugar deste processo; no Windows um
    programa nao apaga a si mesmo enquanto roda, entao o comando fica para a pessoa."""
    text = " ".join(command)
    if paths.is_windows() or not shutil.which(command[0]):
        console.note(f"Para terminar, rode: {text}")
        return
    console.note(f"Removendo o pacote: {text}")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execvp(command[0], command)


def confirmed(console, prompt, assume_yes, default):
    if assume_yes:
        return True
    return console.confirm(prompt, default=default)


def end_terminal_note(console):
    console.note("Abra um terminal novo: este ainda tem o role e as variáveis da configuração antiga.")


# ---------------------------------------------------------------- comandos


def uninstall(console, assume_yes=False):
    """`role uninstall`: escolhe o que remover, mostra, confirma e remove. Devolve o codigo de saida."""
    console.header("roleroster · desinstalar", "Remove desta máquina o que o roleroster criou.")
    env = confluence.read_env_file(paths.env_file())
    notes = []
    actions = [action for action in (
        home_action(), token_action(), shell_action(), aws_action(env), granted_cache_action(),
        granted_program_action(notes), awscli_program_action(notes), fzf_program_action(), package_action(notes),
    ) if action]
    for note in notes:
        console.note(note)
    if not actions:
        console.note("Nada mais a remover." if notes else "Nada do roleroster nesta máquina.")
        return 0
    if assume_yes:
        chosen = [action for action in actions if action.checked]
    elif not console.interactive():
        console.fail("Desinstalar exige um terminal para escolher. Para os itens padrão, use role uninstall --yes.")
        return 1
    else:
        picked = console.choose_many("O que remover?", [(a.label, a.hint) for a in actions], [a.checked for a in actions])
        chosen = [actions[index] for index in picked]
    if not chosen:
        console.note("Nada foi removido.")
        return 0
    kept = [f"Fica: {action.label} ({action.hint})" for action in actions if action not in chosen]
    show_plan(console, "Vai sair:", chosen, kept)
    if not confirmed(console, "Remover? Não dá para desfazer.", assume_yes, default=False):
        console.note("Nada foi removido.")
        return 0
    failed = run_all(console, chosen)
    if any(action.key == "shell" for action in chosen):
        end_terminal_note(console)
    if any(action.key == "package" for action in chosen):
        if failed:
            console.note("O pacote ficou, para você rodar role uninstall de novo depois de resolver o que falhou.")
        else:
            finish_package(console, package_command())
    return 1 if failed else 0


def clean_setup(console, assume_yes=False):
    """`role clean-setup`: apaga a configuracao inteira para o proximo `role init` comecar do zero."""
    env = confluence.read_env_file(paths.env_file())
    source = preset.installed_source()
    actions = [action for action in (home_action(), token_action(), shell_action(), aws_action(env),
                                     granted_cache_action()) if action]
    if not actions:
        console.note("Não há configuração do roleroster nesta máquina. Para configurar: role init")
        return 0
    if not assume_yes and not console.interactive():
        console.fail("Sem terminal para confirmar. Use role clean-setup --yes.")
        return 1
    keeps = ["Ficam: o pacote roleroster, o Granted e a AWS CLI."]
    show_plan(console, "Apaga a configuração do roleroster, para começar do zero:", actions, keeps)
    if not confirmed(console, "Apagar e começar do zero?", assume_yes, default=False):
        console.note("Nada foi apagado.")
        return 0
    failed = run_all(console, actions)
    again = f"role init --preset {source}" if source else "role init"
    console.note(f"Para configurar de novo: {again} e depois role sso.")
    return 1 if failed else 0


def cache_steps(env):
    """[(o que vai ser limpo, o que foi limpo, funcao)] do que o clean-cache limpa e existe."""
    state = paths.state_dir()
    session = [state / name for name in SESSION_STATE if (state / name).exists()]
    sync_cache = [path for path in (synccache.state_path(), synccache.pages_path()) if path.exists()]
    _, credentials = aws_files(env)
    steps = []
    if session:
        steps.append(("a sessão compartilhada entre os terminais",
                      "Sessão compartilhada limpa (os terminais largam o perfil no próximo prompt)",
                      lambda: [remove(path) for path in session]))
    if credentials.is_file() and exported_count(credentials):
        label = exported_label(credentials)
        removed = "removida" if exported_count(credentials) == 1 else "removidas"
        steps.append((f"{label} em {tilde(credentials)}", f"{label.capitalize()} {removed} de {tilde(credentials)}",
                      lambda: prune_exported(credentials)))
    if sync_cache:
        steps.append(("o cache do sync", "Cache do sync limpo (o próximo role sso busca no Confluence)",
                      lambda: [remove(path) for path in sync_cache]))
    if granted.executable():
        steps.append(("os tokens SSO e as credenciais em cache do Granted",
                      "Tokens SSO e credenciais em cache do Granted limpos",
                      lambda: [run_quiet([granted.executable(), *args]) for args in GRANTED_CACHES]))
    return steps


def clean_cache(console, assume_yes=False):
    """`role clean-cache`: o proximo `role sso` faz o login do zero. A configuracao nao muda."""
    steps = cache_steps(confluence.read_env_file(paths.env_file()))
    if not steps:
        console.note("Não há cache para limpar.")
        return 0
    console.note("Limpa " + "; ".join(plan for plan, _, _ in steps) + ".")
    if console.interactive() and not confirmed(console, "Limpar? O próximo role sso pede o login de novo.",
                                               assume_yes, default=True):
        console.note("Nada foi limpo.")
        return 0
    failed = 0
    for plan, done, step in steps:
        try:
            step()
            console.ok(done)
        except Exception as error:  # cada limpeza e independente
            failed += 1
            console.fail(f"Não consegui limpar {plan}: {error}")
    return 1 if failed else 0

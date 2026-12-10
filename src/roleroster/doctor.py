"""`role doctor`: confere o que o roleroster precisa e diz como consertar.

Tres grupos: instalacao (Granted, fzf, AWS CLI), configuracao (shell, Granted, navegador,
arquivos da AWS) e Confluence. Cada verificacao vira ✔ (ok), ! (aviso) ou ✖ (falha), com a
dica logo abaixo. `role fix` (ou `role doctor --fix`) aplica o que tem conserto automatico, e o que apaga algo
pergunta antes; `--online` testa o token no Confluence. So o Granted tem instalacao automatica (`role fix`, ou
`role init`); fzf e AWS CLI mostram o comando do seu sistema. Os consertos mais novos vivem em fixes/, um modulo
por problema.
"""
import functools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import (
    awscli_install,
    browsers,
    confluence,
    fixes,
    fzf_install,
    granted,
    granted_install,
    init,
    onboarding,
    paths,
    settings,
    synccache,
    vault,
)
from . import awsconfig as sync
from .fixes.base import FAIL, OK, WARN, Result  # noqa: F401  (o resto da lib e os testes importam daqui)

TESTED_GRANTED = granted_install.VERSION

INSTALL_HINTS = {
    "fzf": {
        "darwin": "brew install fzf",
        "linux": "sudo apt install fzf (ou o gerenciador da sua distribuição)",
        "windows": "winget install fzf",
    },
}


def install_hint(tool):
    platform = {"darwin": "darwin", "win32": "windows"}.get(sys.platform, "linux" if sys.platform.startswith("linux") else "")
    return INSTALL_HINTS[tool].get(platform, "veja a documentação do programa para o seu sistema")


def granted_version():
    try:
        command = [granted.executable() or "granted", "--version"]
        done = subprocess.run(command, **paths.CAPTURE_TEXT, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    match = re.search(r"\d+\.\d+\.\d+", done.stdout + done.stderr)
    return match.group() if match else ""


# ---------------------------------------------------------------- instalacao


def check_python():
    version = ".".join(map(str, sys.version_info[:3]))
    return [Result(OK, f"Python {version}")]


def find_assume():
    """O script assume do Granted (assume.ps1 no Windows), no PATH ou onde o `role init` o instala."""
    if paths.is_windows():
        folders = os.environ.get("PATH", "").split(os.pathsep) + [str(granted_install.bin_dir())]
        return any(folder and (Path(folder) / "assume.ps1").is_file() for folder in folders)
    brew_assume = Path(os.environ.get("HOMEBREW_PREFIX", "/opt/homebrew"), "bin", "assume")
    assume_paths = [brew_assume, granted_install.bin_dir() / "assume"]
    return bool(shutil.which("assume") or any(path.exists() for path in assume_paths))


def check_granted():
    if not granted.executable():
        hint = f"rode role doctor --fix ou role init para instalar. Manual: {granted_install.manual_hint()}"
        return [Result(FAIL, "Granted não está instalado", hint, fix=granted_install.install)]
    version = granted_version()
    results = []
    if version and version != TESTED_GRANTED:
        hint = f"o roleroster foi testado com a {TESTED_GRANTED}; se algo estranhar, é o primeiro suspeito"
        results.append(Result(WARN, f"Granted {version}", hint))
    else:
        results.append(Result(OK, f"Granted {version or '(versão não identificada)'}"))
    if not find_assume():
        hint = "reinstale o Granted: " + granted_install.manual_hint()
        results.append(Result(FAIL, "Script assume do Granted não encontrado", hint))
    return results


def check_optional_tools():
    results = []
    if fzf_install.executable():
        results.append(Result(OK, "fzf (busca de perfis)"))
    else:
        how = fzf_install.method()
        if how:
            hint = ("role fix instala (pergunta antes). Sem ele a busca usa o seletor próprio do roleroster. "
                    f"Manual: {install_hint('fzf')}")
            fix = functools.partial(fzf_install.install, how)
            plan = [f"Instalação: {fzf_install.describe(how)}.",
                    "É opcional: sem o fzf a busca de perfis usa o seletor próprio."]
        else:
            hint = f"sem ele a busca usa o seletor próprio do roleroster. {install_hint('fzf')}"
            fix, plan = None, ()
        results.append(Result(WARN, "fzf não está instalado (opcional)", hint, fix=fix, plan=plan, ask=True))
    if awscli_install.executable():
        results.append(Result(OK, "AWS CLI"))
    else:
        how = awscli_install.method()
        hint = f"role fix instala (pergunta antes). Manual: {awscli_install.manual_hint()}"
        fix = functools.partial(awscli_install.install, how) if how else None
        plan = ([f"Instalação: {awscli_install.describe(how)}.", "É opcional: serve para usar os perfis depois do login."]
                if how else ())
        results.append(Result(WARN, "AWS CLI não está instalada (opcional)", hint, fix=fix, plan=plan, ask=True))
    return results


# ---------------------------------------------------------------- configuracao


def check_shell():
    shell = init.detect_shell()
    if not shell:
        text = "Não consegui identificar o seu shell (a variável SHELL está vazia)"
        return [Result(WARN, text, "rode role init --shell zsh, bash, fish ou powershell")]
    if shell not in init.SHELLS:
        return [Result(WARN, f"O shell {shell} ainda não é suportado", f"suportados: {', '.join(init.SHELLS)}")]
    rcs = init.rc_paths(shell)
    label = "PowerShell" if shell == "powershell" else shell
    if not all(rc.exists() and init.BEGIN in init.read_rc(rc, shell) for rc in rcs):
        return [Result(FAIL, f"A integração com o {label} não está ligada", "role init", fix=lambda: _run_init(shell))]
    script = Path(init.paths.shell_dir(), init.script_name(shell))
    if not script.exists() or init._read_script(script, shell) != init.packaged_script(shell):
        return [Result(WARN, "O script de shell está desatualizado", "role init", fix=lambda: _run_init(shell))]
    results = [Result(OK, f"Integração com o {label} ligada ({', '.join(onboarding.tilde(rc) for rc in rcs)})")]
    blocked = init.blocked_executables()
    if blocked:
        names = ", ".join(Path(exe).stem for exe in blocked)
        hint = "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned, ou role doctor --fix"
        results.append(Result(FAIL, f"O PowerShell ({names}) bloqueia scripts: o perfil com o role não carrega", hint,
                              fix=lambda: _fix_execution_policy(blocked)))
    return results


def _run_init(shell):
    init.install_script(shell)
    return "script de shell atualizado"


def _fix_execution_policy(blocked):
    for executable in blocked:
        if not init.allow_local_scripts(executable):
            raise RuntimeError("uma regra da sua organização controla a política; peça ao TI")
    return "scripts locais liberados para o seu usuário (RemoteSigned)"


def _fix_granted_config():
    return f"ajustado: {', '.join(granted.ensure_settings())}"


def _fix_granted_browser():
    onboarding.reapply_browser()
    return "navegador gravado no Granted"


def _fix_token_location():
    if onboarding.migrate_token_to_vault(confluence.ENV_PATH):
        return f"token movido para o {vault.name()}"
    return "não consegui mover o token"


def check_granted_config():
    if not granted.executable():
        return []
    path = granted.config_path()
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    wrong = [key for key, value in granted.REQUIRED.items() if granted.current_value(text, key) != value]
    if wrong:
        hint = "sem isso o assume pergunta o sufixo no meio da renovação"
        return [Result(WARN, f"Config do Granted sem {', '.join(wrong)}", hint, fix=_fix_granted_config)]
    return [Result(OK, "Config do Granted (credenciais exportadas)")]


def check_browser():
    key = os.environ.get("ROLEROSTER_BROWSER", "")
    if not key:
        return [Result(WARN, "Navegador ainda não escolhido", "role browser")]
    if key == "none":
        hint = "instale Chrome, Brave, Firefox, Edge ou Chromium e rode role browser"
        return [Result(WARN, "Nenhum navegador compatível foi encontrado na configuração", hint)]
    path = os.environ.get("ROLEROSTER_BROWSER_PATH", "")
    label = browsers.LABELS.get(key, key)
    if not path or not Path(path).exists():
        return [Result(FAIL, f"O {label} escolhido não foi encontrado em {path or '(sem caminho)'}", "role browser")]
    mode = os.environ.get("ROLEROSTER_CONSOLE_MODE", browsers.DEFAULT_MODE)
    how = "containers (Granted)" if key == "firefox" else browsers.mode_label(mode).lower()
    results = [Result(OK, f"Navegador: {label}, console em modo {how}")]
    if granted.browser_missing():
        hint = "sem isso o Granted pergunta o navegador no meio do login"
        results.append(Result(WARN, f"O Granted ainda não tem o {label} como navegador", hint, fix=_fix_granted_browser))
    return results


def check_aws_files():
    config = os.environ.get("AWS_CONFIG_FILE", "")
    if not config:
        return [Result(WARN, "Arquivos da AWS ainda não escolhidos", "role sso")]
    path = Path(config)
    if not path.exists():
        return [Result(FAIL, f"O config da AWS não existe: {onboarding.tilde(path)}", "role sso")]
    name = sync.source_profile()
    if not onboarding.base_exists(path, name):
        return [Result(WARN, f"O perfil base {name} não está no config", "role setup")]
    return [Result(OK, f"Config da AWS com o perfil base {name} ({onboarding.tilde(path)})")]


def check_env_file():
    path = confluence.ENV_PATH
    if not path.exists():
        return [Result(WARN, "Ainda não há .env do roleroster", "role sso")]
    if paths.is_windows():  # o chmod nao existe no Windows: a pasta do perfil do usuario ja e protegida por usuario
        return [Result(OK, ".env na pasta do seu usuário")]
    mode = path.stat().st_mode & 0o777
    if mode != 0o600:
        return [Result(WARN, f".env com permissão {oct(mode)[2:]} (deveria ser 600)",
                       fix=lambda: (path.chmod(0o600), "permissão do .env ajustada para 600")[1])]
    return [Result(OK, ".env com permissão 600")]


# ---------------------------------------------------------------- confluence


def check_confluence(online):
    base, email = os.environ.get("CONFLUENCE_BASE_URL", ""), os.environ.get("CONFLUENCE_EMAIL", "")
    if not (base and email):
        return [Result(WARN, "Confluence ainda não configurado (URL e e-mail)", "role sso")]
    results = [Result(OK, f"Confluence {base} como {email}")]
    in_env = bool(os.environ.get("CONFLUENCE_TOKEN"))
    in_vault = bool(vault.get_token())
    token = confluence.get_token()
    if not token:
        results.append(Result(FAIL, "Sem token do Confluence", "role token"))
    elif in_env and vault.available():
        results.append(Result(WARN, "Token no arquivo .env", f"o {vault.name()} é mais seguro", fix=_fix_token_location))
    elif in_vault:
        results.append(Result(OK, f"Token no {vault.name()}"))
    else:
        results.append(Result(OK, "Token no .env (não há cofre do sistema disponível)"))
    if not os.environ.get("CONFLUENCE_SQUAD_IDS"):
        results.append(Result(WARN, "Nenhum squad escolhido", "role squads"))
    results.append(check_sync_cache())
    if online and token:
        results.append(check_token_online(base, email, token))
    return results


def check_sync_cache():
    value = settings.get("sync_cache")
    seconds = synccache.parse_duration(value)
    if seconds is None:
        hint = f"vale o padrão ({synccache.DEFAULT}); role cache-time escolhe outro"
        return Result(WARN, f"Tempo do cache do Confluence inválido: {value}", hint)
    how = f"a cada {synccache.describe(seconds)}" if seconds else "a cada uso (sem cache)"
    return Result(OK, f"Busca no Confluence {how}")


def check_token_online(base, email, token):
    try:
        confluence.REQUEST_TIMEOUT = 8
        confluence.check_credentials(base, email, token)
    except confluence.ConfluenceAuthError:
        return Result(FAIL, "O Confluence recusou o token", "role token")
    except confluence.ConfluenceError as error:
        return Result(WARN, f"Não consegui verificar o token agora ({error})")
    return Result(OK, "O Confluence aceitou o token")


# ---------------------------------------------------------------- execucao


def collect(online=False):
    """[(titulo do grupo, [Result])]."""
    return [
        ("Instalação", check_python() + check_granted() + check_optional_tools()),
        ("Configuração", check_shell() + check_granted_config() + check_browser() + check_aws_files() + check_env_file()
                          + fixes.collect()),
        ("Confluence", check_confluence(online)),
    ]


def show(console, groups):
    shown = {OK: console.ok, WARN: console.warn, FAIL: console.fail}
    for title, results in groups:
        console.step(1, 1, title)
        for result in results:
            shown[result.status](result.text)
            if result.hint:
                console.note(result.hint)


def confirmed(console, result):
    """Mostra o plano de um conserto que pergunta antes e pergunta. Sem resposta, vale "nao".

    O que apaga ou reescreve algo (`destructive`) tem "Não" de padrao; o que so instala algo opcional, "Sim".
    """
    for line in result.plan:
        console.note(line)
    if not console.interactive():
        console.warn(f"Pulei ({result.text}): ele pergunta antes e aqui não há terminal para responder.")
        return False
    try:
        return console.confirm("Aplicar este conserto?", default=not result.destructive)
    except EOFError:
        return False


def apply_fixes(console, groups):
    """Roda o conserto automatico de cada aviso ou falha que tem um. Devolve quantos aplicou.

    O que apaga ou reescreve algo do usuario (`destructive`) e o que instala algo opcional (`ask`) mostram o plano
    e perguntam antes, sem opcao de pular a pergunta.
    """
    applied = 0
    for _, results in groups:
        for result in results:
            if result.status == OK or not result.fix:
                continue
            if result.ask and not confirmed(console, result):
                console.note("Não mexi em nada neste item.")
                continue
            try:
                console.ok(result.fix())
                applied += 1
            except Exception as error:
                console.fail(f"Não consegui consertar ({result.text}): {error}")
    return applied


def run(console, fix=False, online=False):
    """Mostra o diagnostico. Devolve 1 se alguma verificacao falhou, senao 0."""
    groups = collect(online)
    show(console, groups)
    results = [r for _, group in groups for r in group]
    fixable = [r for r in results if r.status != OK and r.fix]
    if fix and fixable:
        console.step(1, 1, "Consertos")
        apply_fixes(console, groups)
        groups = collect(online)
        results = [r for _, group in groups for r in group]
    counts = {status: sum(r.status == status for r in results) for status in (OK, WARN, FAIL)}
    console.step(1, 1, "Resumo")
    summary = f"{len(results)} verificações: {counts[OK]} ok, {counts[WARN]} avisos, {counts[FAIL]} falhas"
    (console.fail if counts[FAIL] else console.warn if counts[WARN] else console.ok)(summary)
    if fixable and not fix:
        console.note("Rode role fix para consertar o que tem conserto automático (o que apaga algo pergunta antes).")
    return 1 if counts[FAIL] else 0

"""Comandos de terminal por tras do `role`: sync, squads, setup, status, sessao e busca de perfil.

  roleroster sync [-I] [--cached] atualiza o ~/.aws/config com o Confluence (--cached: respeita o cache)
  roleroster squads               escolhe de quais squads listar os perfis
  roleroster setup                preenche o trecho inicial do config (sso-session e perfil base)
  roleroster status               mostra ate quando a credencial vale, se renova sozinha e o ultimo sync
  roleroster cache-time [duracao] de quanto em quanto tempo o role sso busca no Confluence
  roleroster session-save P EXP   grava a sessao compartilhada (usado pelo sso e pela renovacao)
  roleroster pick [termos...]     escolhe um perfil (fzf, ou um seletor proprio) e imprime o nome
  roleroster prune-exported [P]   limpa os perfis *-exported do credentials, menos o P

No primeiro uso o `sync` pergunta o que faltar no .env (URL, e-mail, token e
squads). Fora de um terminal interativo ele nao pergunta. O `sync` nunca
derruba o comando: se o Confluence falhar, avisa e o config atual continua
valendo; so cancelar a configuracao (Ctrl-C) interrompe, com saida 130. Os
avisos vao para o stderr; o stdout fica livre para o nome do perfil escolhido.

O `role sso` e o `role console` chamam `sync --cached`: dentro do tempo do cache (synccache.py) o
Confluence nao e chamado. O `role sync` explicito, e o `role sso -R`, sempre buscam.

Projetos inativos (paginas dentro de uma pasta "Inativos ...") ficam fora por
padrao; `sync -I` / `sync --inactives` os traz de volta.

O `pick` poe primeiro os perfis usados por ultimo, e `pick -` devolve o anterior ao ultimo
(o `role sso -`). Se nada combina com a busca e os perfis vieram do cache, ele busca no Confluence
e procura de novo. Codigos de saida: 0 escolheu, 1 nada encontrado, 130 cancelado,
3 sem fzf e sem terminal para o seletor proprio (o shell cai no seletor do Granted).
"""
import argparse
import contextlib
import datetime
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import awsconfig as sync
from . import (
    browsers,
    cleanup,
    confluence,
    doctor,
    fixes,
    fzf_install,
    granted,
    granted_install,
    helptext,
    onboarding,
    paths,
    preset,
    settings,
    staging,
    synccache,
    ui,
)
from .confluence import ConfluenceAuthError, ConfluenceError

EXPORT_SUFFIX = "-exported"
SYNC_TIMEOUT = 8  # segundos por requisicao ao Confluence
EXIT_NOT_FOUND = 1
EXIT_USAGE = 2
EXIT_NO_FZF = 3
EXIT_CANCELLED = 130
SESSION_FILE = paths.session_file()
RENEW_WINDOW = 12 * 3600  # a renovacao automatica vale por ate 12 h depois do sso
DEFAULT_LIFETIME = 3600  # se o assume nao informar a expiracao, assume 1 h
MAX_RECENT = 20  # perfis usados por ultimo, que o seletor mostra primeiro

ARN_RE = re.compile(r"arn:aws:iam::(\d{12}):role/([\w+=,.@/-]+)")
HEADING_RE = re.compile(r"^#\s*-{3,}\s*(.*?)\s*-*\s*$")
SECTION_RE = re.compile(r"^\[(.+)\]$")
MAX_TITLE_WIDTH = 30
INACTIVE_MARK = "[inativo]"  # o sync_aws_config.py escreve isto no cabecalho do grupo
RED = "\033[31m"
RESET = "\033[0m"


def default_credentials_path():
    """~/.aws/credentials, ou o arquivo de AWS_SHARED_CREDENTIALS_FILE."""
    return Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or Path.home() / ".aws" / "credentials").expanduser()


def config_path(args):
    """--aws-config, ou AWS_CONFIG_FILE (que o onboarding pode ter acabado de gravar)."""
    return Path(args.aws_config) if args.aws_config else sync.default_config_path()


def credentials_path(args):
    return Path(args.credentials) if args.credentials else default_credentials_path()


def warn(message):
    print(message, file=sys.stderr)


# ---------------------------------------------------------------- sync


def with_token_renewal(console, action, label=None):
    """Roda action(). Se o token falhar num terminal, pede outro e tenta uma vez mais.

    Com `label`, mostra um spinner enquanto action() roda (so quando action nao pergunta nada).
    """
    def run():
        with ui.spinner(label) if label else contextlib.nullcontext():
            return action()

    try:
        return run()
    except ConfluenceAuthError as error:
        if not console.interactive():
            raise
        onboarding.renew_token(console, f"O token do Confluence não vale mais: {error}.")
        return run()


def cache_ttl():
    """Segundos de cache escolhidos. Um valor estragado no .env vale como o padrao (o `role doctor` avisa)."""
    return synccache.seconds_or_default(settings.get("sync_cache"))


def sync_key(target, squad_ids, include_inactive):
    """Chave do cache: tudo o que muda o resultado do sync. Mudou algum, o proximo `role sso` busca de novo."""
    return synccache.make_key(
        confluence=os.environ.get("CONFLUENCE_BASE_URL", "").rstrip("/"),
        squads=sorted(squad_ids),
        inactives=bool(include_inactive),
        base_profile=sync.source_profile(),
        config=str(Path(target).expanduser().resolve()),
        role_section=settings.get("role_section"),
        inactive_prefix=settings.get("inactive_prefix"),
        preset=hashlib.sha256((preset.installed_text() or "").encode("utf-8")).hexdigest(),
    )


def has_generated_block(target):
    """O config ainda tem o bloco do Confluence (apagado ou editado fora do roleroster, o cache nao vale)."""
    try:
        return sync.BEGIN in Path(target).read_text(encoding="utf-8")
    except OSError:
        return False


def cache_summary(state, squads, now=None):
    profiles = state.get("profiles")
    count = ui.plural(profiles, "perfil", "perfis") if isinstance(profiles, int) else "perfis"
    age = humanize((now or time.time()) - state["at"])
    return f"{count} · {ui.plural(squads, 'squad')} · do cache, atualizado há {age} (-R busca agora)"


def cmd_sync(args, console=None):
    """Sync com o Confluence. Com --cached (o `role sso` e o `role console`), dentro do tempo do cache nao busca nada."""
    console = console or ui.make_console()
    confluence.REQUEST_TIMEOUT = SYNC_TIMEOUT
    try:
        onboarding.ensure_ready(console)
        target = config_path(args)
        squad_ids = confluence.parse_ids(os.environ["CONFLUENCE_SQUAD_IDS"])
        key = sync_key(target, squad_ids, args.inactives)
        if getattr(args, "cached", False) and has_generated_block(target):
            state = synccache.fresh(key, cache_ttl())
            if state:
                synccache.note_result("cache")
                warn(ui.note_line(cache_summary(state, len(squad_ids))))
                return 0
        context = synccache.context_for(os.environ.get("CONFLUENCE_BASE_URL", "").rstrip("/"), settings.get("role_section"))
        pages = synccache.load_pages(context)
        plan = with_token_renewal(
            console,
            lambda: sync.plan_sync(target, sync.source_profile(), squad_ids, args.inactives, page_cache=pages),
            label="Sincronizando com o Confluence",
        )
        if plan.has_changes:
            sync.write_config(target, plan)
    except ConfluenceError as error:
        synccache.note_result("failed")
        warn(ui.fail_line(f"Sync ignorado, usando o config atual: {error}"))
        return 0
    except OSError as error:  # gravar o config (permissao, disco cheio): o config atual continua valendo
        synccache.note_result("failed")
        warn(ui.fail_line(f"Sync ignorado, não consegui gravar o config: {error.strerror or error}"))
        return 0
    synccache.save_pages(context, pages)
    synccache.remember(key, len(plan.selection.profiles))
    selection = plan.selection
    summary = f"{ui.plural(len(selection.profiles), 'perfil', 'perfis')} · {ui.plural(len(squad_ids), 'squad')}"
    if plan.has_changes:
        summary += f" · +{plan.added} -{plan.removed} ~{plan.changed}"
    if plan.stats["inactive_skipped"]:
        summary += f" · {plan.stats['inactive_skipped']} inativos fora (-I)"
    warn(ui.ok_line(summary))
    for label, names in (
        ("nome inválido", selection.invalid),
        ("já existirem fora do bloco", selection.reserved),
        ("mesmo nome com ARNs diferentes", selection.conflicts),
    ):
        if names:
            warn(ui.note_line(f"Ignorados por {label}: {', '.join(names)}"))
    warn_hidden_by_credentials(target)
    return 0


def warn_hidden_by_credentials(config):
    """Avisa quando o ~/.aws/credentials redefine um perfil do config (o Granted usa o do credentials)."""
    try:
        names = fixes.credentials.shadows(config)
    except (OSError, UnicodeDecodeError):
        return
    if names:
        warn(ui.note_line(f"O {fixes.credentials.shown(fixes.credentials.default_file())} define {', '.join(names)}, "
                          "e o Granted usa essa definição no lugar da do config. Rode role fix."))


def cmd_squads(args, console=None):
    """Abre o seletor de squads, grava a escolha e roda o sync."""
    console = console or ui.make_console()
    if not console.interactive():
        warn(ui.fail_line("Escolher os squads exige um terminal interativo."))
        return 1
    confluence.REQUEST_TIMEOUT = SYNC_TIMEOUT
    try:
        with staging.transaction():  # cancelado no meio, nada e gravado
            onboarding.ensure_ready(console, need_squads=False)
            with_token_renewal(console, lambda: onboarding.choose_squads(console))
    except ConfluenceError as error:
        warn(ui.fail_line(f"Squads não alterados: {error}"))
        return 1
    return cmd_sync(argparse.Namespace(aws_config=args.aws_config, inactives=False), console)


def cmd_setup(args, console=None):
    """Preenche o trecho inicial do config (sso-session e perfil base).

    Com --advanced pergunta tambem os valores que normalmente usam o padrao
    (sessao, regioes, nome e role do perfil base, perfis extras e a pasta raiz do Confluence).
    """
    console = console or ui.make_console()
    advanced = getattr(args, "advanced", False)
    if not console.interactive():
        warn(ui.fail_line("O setup exige um terminal interativo."))
        return 1
    try:
        with staging.transaction():  # cancelado no meio, nada e gravado
            onboarding.ensure_ready(console, need_squads=False, advanced=advanced)
            onboarding.ensure_initial_section(console, confluence.ENV_PATH, force=True, advanced=advanced)
            if advanced:
                root = onboarding.ask_root_id(console, settings.from_user_or_preset("root_id"))
                confluence.save_env({"CONFLUENCE_ROOT_ID": root}, path=confluence.ENV_PATH)
    except ConfluenceError as error:
        warn(ui.fail_line(f"Setup interrompido: {error}"))
        return 1
    return 0


def cmd_browser(args, console=None):
    """Escolhe o navegador do console e do login SSO e como as contas abrem no console."""
    console = console or ui.make_console()
    if not console.interactive():
        warn(ui.fail_line("Escolher o navegador exige um terminal interativo."))
        return 1
    onboarding.Steps(console, {"browser": onboarding.TITLE_BROWSER}).begin("browser")
    onboarding.ask_browser(console, confluence.ENV_PATH)
    return 0


def cmd_preset(args, console=None):
    """Mostra o preset instalado, instala um (caminho, URL https ou repositorio git), atualiza ou remove."""
    console = console or ui.make_console()
    if args.remove:
        warn(ui.ok_line("Preset removido") if preset.remove() else ui.note_line("Não havia preset instalado."))
        return 0
    source = args.source
    if args.update:
        if source:
            warn(ui.fail_line("Use --update sem origem: ele busca de onde o preset foi instalado."))
            return 1
        source = preset.installed_source()
        if not source:
            warn(ui.fail_line("Não sei de onde veio o preset. Instale de novo com role preset <origem>."))
            return 1
    if not source:
        values, extra = preset.load_installed(), preset.load_installed_profiles()
        if not values and not extra:
            warn(ui.note_line("Nenhum preset instalado. Instale com role preset <caminho, URL https ou repo.git#arquivo>."))
            return 0
        console.summary("Preset instalado", preset.describe({"values": values, "profiles": extra}))
        return 0
    try:
        change = preset.prepare(console, source, assume_yes=args.yes, update=args.update)
    except preset.PresetError as error:
        warn(ui.fail_line(str(error)))
        return 1
    if change is None:
        warn(ui.note_line("Nada foi instalado."))
        return 1
    preset.apply(console, change)
    if not change.unchanged:
        onboarding.warn_preset_conflicts(console, change.parsed["values"], change.source)
    return 0


def cmd_notices(args):
    """Liga ou desliga os avisos de andamento da renovacao automatica (desligados por padrao)."""
    enabled = os.environ.get("ROLEROSTER_RENEW_NOTICES", "0") == "1"
    if args.state is None:
        state = "ligados" if enabled else "desligados"
        warn(ui.note_line(f"Avisos de renovação {state}. Mude com role notices on ou role notices off."))
        return 0
    turn_on = args.state == "on"
    confluence.save_env({"ROLEROSTER_RENEW_NOTICES": "1" if turn_on else "0"}, path=confluence.ENV_PATH)
    if turn_on:
        warn(ui.ok_line("Avisos de renovação ligados"))
    else:
        warn(ui.ok_line("Avisos de renovação desligados (as falhas continuam aparecendo)"))
    return 0


def cache_status(now=None):
    """Uma linha: quando foi o ultimo sync e de quanto em quanto tempo o `role sso` busca no Confluence."""
    ttl = cache_ttl()
    how = "a cada uso (sem cache)" if not ttl else f"a cada {synccache.describe(ttl)}"
    if not os.environ.get(settings.ENV_VARS["sync_cache"]) and preset.load_installed().get("sync_cache"):
        how += ", pelo preset"
    last = synccache.last_fetch()
    when = "nenhum sync ainda" if last is None else f"último sync há {humanize((now or time.time()) - last)}"
    return f"Perfis: {when}; o role sso busca no Confluence {how} (role cache-time muda)"


def cmd_cache_time(args, console=None):
    """Mostra ou muda de quanto em quanto tempo o `role sso` e o `role console` buscam no Confluence."""
    console = console or ui.make_console()
    if args.value:
        value = synccache.canonical(args.value)
        if value is None:
            warn(ui.fail_line(f"Duração inválida: {args.value}. Use sempre, 10m, 30m, 1h, 12h ou 24h (até 24 h)."))
            return EXIT_USAGE
        warn(ui.ok_line(onboarding.save_sync_cache(value, confluence.ENV_PATH)))
        return 0
    warn(ui.note_line(cache_status()))
    if console.interactive():
        onboarding.ask_sync_cache(console, confluence.ENV_PATH)
    return 0


def cmd_uninstall(args, console=None):
    """Escolhe o que remover do que o roleroster criou e remove (veja cleanup.py)."""
    return cleanup.uninstall(console or ui.make_console(), assume_yes=args.yes)


def cmd_clean_setup(args, console=None):
    """Apaga a configuracao inteira para o proximo role init comecar do zero."""
    return cleanup.clean_setup(console or ui.make_console(), assume_yes=args.yes)


def cmd_clean_cache(args, console=None):
    """Limpa a sessao, as credenciais exportadas, o cache do sync e os logins guardados pelo Granted."""
    return cleanup.clean_cache(console or ui.make_console(), assume_yes=args.yes)


def cmd_doctor(args, console=None):
    """Confere a instalacao e a configuracao e diz como consertar."""
    confluence.load_env_file()
    return doctor.run(console or ui.make_console(), fix=args.fix, online=args.online)


def cmd_fix(args, console=None):
    """Aplica os consertos do `role doctor`; o que apaga algo mostra o plano e pergunta antes."""
    confluence.load_env_file()
    return doctor.run(console or ui.make_console(), fix=True, online=args.online)


def cmd_token(args, console=None):
    """Troca o token do Confluence (valida antes de guardar)."""
    console = console or ui.make_console()
    if not console.interactive():
        warn(ui.fail_line("Trocar o token exige um terminal interativo."))
        return 1
    if not (os.environ.get("CONFLUENCE_BASE_URL") and os.environ.get("CONFLUENCE_EMAIL")):
        warn(ui.fail_line("Configure o Confluence primeiro: rode role sso."))
        return 1
    try:
        onboarding.ask_token(console, confluence.ENV_PATH)
    except ConfluenceError as error:
        warn(ui.fail_line(str(error)))
        return 1
    return 0


def cmd_open_console(args, stdin=None):
    """Interno: abre a URL do console (lida do stdin) numa janela visitante.

    A URL carrega credenciais temporarias; por isso vem pelo stdin e nao como argumento.
    """
    if stdin is None and hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")  # no Windows o padrao e a pagina de codigo local
    url = (stdin or sys.stdin).readline().strip()
    browser_path = os.environ.get("ROLEROSTER_BROWSER_PATH", "")
    if not browser_path or not Path(browser_path).exists():
        warn(ui.fail_line("Navegador não configurado para o modo visitante. Rode role browser."))
        return 1
    try:
        browsers.open_guest(url, browser_path)
    except (ValueError, OSError) as error:
        warn(ui.fail_line(f"Não consegui abrir a janela visitante: {error}"))
        return 1
    return 0


# ---------------------------------------------------------------- sessao e renovacao


def parse_expiration(text):
    """Epoch de uma expiracao ISO 8601 (2026-11-26T05:31:01-03:00, com Z ou fracao). None se nao entender."""
    text = re.sub(r"\.\d+", "", (text or "").strip()).replace("Z", "+00:00")
    try:
        moment = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return int(moment.timestamp())


def read_session(path):
    session = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                session[key.strip()] = value.strip()
    return session


def write_session(path, session):
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, "".join(f"{key}={value}\n" for key, value in session.items()))


def clock(epoch):
    return datetime.datetime.fromtimestamp(epoch).strftime("%H:%M")


def humanize(seconds):
    minutes = max(0, int(seconds // 60))
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def describe_session(session, now):
    """Texto de uma linha: ate quando a credencial vale e se renova sozinha."""
    expires, renew_until = int(session["expires"]), int(session["renew_until"])
    text = f"{session['profile']}: credencial válida até {clock(expires)} ({humanize(expires - now)})"
    if session.get("renew") != "1":
        return text + "; renovação automática desligada"
    if renew_until <= now:
        return text + "; a janela de renovação automática terminou (rode role sso)"
    return text + f"; renova sozinha até {clock(renew_until)} (role sso -N desliga)"


def cmd_session_save(args):
    """Grava a sessao compartilhada. --renewed mantem a janela e a escolha de renovar."""
    now = int(time.time())
    expires = parse_expiration(args.expiration) or now + DEFAULT_LIFETIME
    if args.renewed:
        previous = read_session(SESSION_FILE)
        renew_until = int(previous.get("renew_until", now + RENEW_WINDOW))
        renew = previous.get("renew", "1")
    else:
        renew_until = now + RENEW_WINDOW
        renew = "0" if args.no_renew else "1"
    session = {"profile": args.profile, "expires": expires, "renew_until": renew_until, "renew": renew}
    write_session(SESSION_FILE, session)
    if not args.renewed:
        warn(ui.ok_line(describe_session({k: str(v) for k, v in session.items()}, now)))
    elif os.environ.get("ROLEROSTER_RENEW_NOTICES", "0") == "1":  # renovacao e rotina: so avisa com `role notices on`
        warn(ui.ok_line(f"{args.profile} renovado, válido até {clock(expires)} ({humanize(expires - now)})"))
    return 0


def cmd_status(args):
    session = read_session(SESSION_FILE)
    if not session.get("expires"):
        warn(ui.note_line("Nenhuma sessão compartilhada (rode role sso)."))
        warn(ui.note_line(cache_status()))
        return 1
    warn(ui.ok_line(describe_session(session, int(time.time()))))
    warn(ui.note_line(cache_status()))
    return 0


# ---------------------------------------------------------------- pick


def read_entries(config_text):
    """Perfis do config para o seletor, sem os `*-exported`.

    O titulo de cada perfil e o cabecalho `# --- Titulo` mais proximo acima.
    Se o cabecalho termina em `[inativo]`, o perfil e marcado como inativo e o
    marcador sai do titulo.
    """
    entries = []
    title = ""
    inactive = False
    current = None
    for raw in config_text.splitlines():
        line = raw.strip()
        heading = HEADING_RE.match(line)
        if heading:
            title = heading.group(1)
            inactive = title.endswith(INACTIVE_MARK)
            if inactive:
                title = title[: -len(INACTIVE_MARK)].rstrip()
            current = None
            continue
        if not line or line[0] in "#;":
            continue
        section = SECTION_RE.match(line)
        if section:
            name = section.group(1).strip()
            current = None
            if name.startswith("profile ") and not name.endswith(EXPORT_SUFFIX):
                current = {
                    "name": name[len("profile "):].strip(),
                    "title": title,
                    "inactive": inactive,
                    "keys": {},
                }
                entries.append(current)
            continue
        key, sep, value = line.partition("=")
        if current is not None and sep:
            current["keys"][key.strip().lower()] = value.strip()
    return entries


def detail(entry):
    keys = entry["keys"]
    match = ARN_RE.search(keys.get("role_arn", ""))
    if match:
        account, role = match.group(1), match.group(2).rsplit("/", 1)[-1]
    else:
        account, role = keys.get("sso_account_id", ""), keys.get("sso_role_name", "")
    return "  ".join(part for part in (account, role, keys.get("region", "")) if part)


def format_lines(entries, color=False):
    """Uma linha por perfil: nome, [inativo], titulo da pagina, conta, role e regiao.

    A coluna [inativo] so existe quando ha algum inativo na lista, e vai em
    vermelho (codigo ANSI, lido pelo fzf com --ansi) quando color=True.
    """
    name_width = max((len(e["name"]) for e in entries), default=0)
    title_width = min(MAX_TITLE_WIDTH, max((len(e["title"]) for e in entries), default=0))
    show_mark = any(e["inactive"] for e in entries)
    lines = []
    for e in entries:
        mark = ""
        if show_mark:
            text = INACTIVE_MARK if e["inactive"] else " " * len(INACTIVE_MARK)
            mark = f"{RED}{text}{RESET}" if color and e["inactive"] else text
            mark += "  "
        title = e["title"][:title_width]
        lines.append(f"{e['name']:<{name_width}}  {mark}{title:<{title_width}}  {detail(e)}".rstrip())
    return lines


def exact_match(terms, entries):
    return terms[0] if len(terms) == 1 and any(e["name"] == terms[0] for e in entries) else None


# ---------------------------------------------------------------- perfis usados por ultimo


def recent_path():
    return paths.state_dir() / "recent"


def read_recent():
    """Nomes dos perfis escolhidos por ultimo, o mais recente primeiro."""
    try:
        lines = recent_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip()]


def record_recent(name):
    """Poe `name` no topo da lista (sem repetir). Sem como gravar, segue sem ela: e so a ordem do seletor."""
    names = [name] + [other for other in read_recent() if other != name]
    path = recent_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_private(path, "\n".join(names[:MAX_RECENT]) + "\n")
    except OSError:
        pass


def order_by_recent(entries, recent):
    """Os usados por ultimo primeiro, na ordem de uso; o resto segue a ordem do config."""
    rank = {name: index for index, name in enumerate(recent)}
    return sorted(entries, key=lambda entry: rank.get(entry["name"], len(rank)))


def previous_profile(entries):
    """O perfil escolhido antes do ultimo (o `role sso -`), se ele ainda esta no config."""
    recent = read_recent()
    available = {entry["name"] for entry in entries}
    return recent[1] if len(recent) > 1 and recent[1] in available else None


# ---------------------------------------------------------------- escolha


def run_fzf(lines, query, list_only, fzf="fzf"):
    if list_only:
        command = [fzf, "--ansi", "--filter", query]
    else:
        command = [
            fzf, "--ansi", "--height=60%", "--reverse", "--prompt=perfil> ",
            "--header=digite parte do nome, cliente, conta ou role", "--query", query,
            "--select-1", "--exit-0",
        ]
    return subprocess.run(command, input="\n".join(lines), stdout=subprocess.PIPE, encoding="utf-8")


def filter_entries(entries, terms):
    """Sem fzf: os perfis cuja linha (nome, titulo, conta, role, regiao) contem todos os termos, sem diferenciar caixa."""
    lowered = [term.lower() for term in terms]
    return [entry for entry, line in zip(entries, format_lines(entries))
            if all(term in line.lower() for term in lowered)]


def terminal_for_picker():
    return sys.stdin.isatty() and sys.stderr.isatty()


def pick_without_fzf(entries, terms, list_only):
    """Seletor proprio (questionary, com filtro) quando o fzf nao esta instalado, o comum no Windows.

    Devolve (codigo, nomes). Sem terminal, ou se o terminal nao aceitar o seletor, devolve EXIT_NO_FZF e o shell
    cai no seletor do Granted, como antes.
    """
    matching = filter_entries(entries, terms)
    if not matching:
        return EXIT_NOT_FOUND, []
    if list_only:
        return 0, [entry["name"] for entry in matching]
    if len(matching) == 1:
        return 0, [matching[0]["name"]]
    if not terminal_for_picker():
        return EXIT_NO_FZF, []
    try:
        index = ui.PromptConsole().choose_filtered("Perfil", format_lines(matching))
    except (KeyboardInterrupt, EOFError):
        return EXIT_CANCELLED, []
    except Exception:  # o terminal nao aceitou o prompt_toolkit (console sem suporte): vale o seletor do Granted
        return EXIT_NO_FZF, []
    return (0, [matching[index]["name"]]) if index is not None else (EXIT_CANCELLED, [])


def choose(path, terms, list_only):
    """Devolve (codigo, nomes): 0 com o(s) escolhido(s), EXIT_NOT_FOUND, EXIT_CANCELLED ou EXIT_NO_FZF."""
    entries = order_by_recent(read_entries(path.read_text(encoding="utf-8")), read_recent())
    chosen = exact_match(terms, entries)
    if chosen:
        return 0, [chosen]
    fzf = fzf_install.executable()  # no PATH ou na pasta onde o role init o instala
    if not fzf:
        return pick_without_fzf(entries, terms, list_only)
    candidates = format_lines(entries, color=not os.environ.get("NO_COLOR"))
    result = run_fzf(candidates, " ".join(terms), list_only, fzf)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if result.returncode == 0 and lines:
        names = [line.split(None, 1)[0] for line in lines]
        return 0, names if list_only else names[:1]
    return (EXIT_NOT_FOUND, []) if result.returncode == 1 else (EXIT_CANCELLED, [])


def emit(args, names):
    """Entrega o(s) nome(s) escolhido(s): no stdout, ou no arquivo de --output.

    O PowerShell usa o --output: se ele capturasse o stdout, o seletor (fzf ou o proprio) ficaria sem o console,
    porque no Windows o desenho na tela passa pelo handle do stdout.
    """
    output = getattr(args, "output", None)
    if output:
        Path(output).write_text("\n".join(names) + "\n", encoding="utf-8")
    else:
        print("\n".join(names))


def cmd_pick(args):
    path = config_path(args)
    if not path.exists():
        warn(ui.fail_line(f"O config da AWS não existe: {onboarding.tilde(path)}. Rode role sync para criá-lo."))
        return EXIT_NOT_FOUND
    if args.terms == ["-"]:
        previous = previous_profile(read_entries(path.read_text(encoding="utf-8")))
        if not previous:
            warn(ui.note_line("Ainda não há um perfil anterior (role sso - alterna entre os dois últimos)."))
            return EXIT_NOT_FOUND
        record_recent(previous)
        emit(args, [previous])
        return 0
    code, names = choose(path, args.terms, args.list)
    if code == EXIT_NOT_FOUND and not args.list and synccache.served_from_cache():
        warn(ui.note_line("Nada encontrado nos perfis do cache; buscando no Confluence."))
        cmd_sync(argparse.Namespace(aws_config=args.aws_config, inactives=args.inactives, cached=False))
        code, names = choose(path, args.terms, args.list)
    if code == 0:
        if not args.list:
            record_recent(names[0])
        emit(args, names)
    elif code == EXIT_NOT_FOUND:
        hint = "" if args.inactives else " (projetos inativos só aparecem com -I)"
        warn(ui.note_line(f"Nenhum perfil encontrado para: {' '.join(args.terms)}{hint}"))
    return code


# ---------------------------------------------------------------- prune


def prune_exported(text, keep):
    """Remove do credentials as secoes `*-exported`, menos `keep`."""
    kept = []
    skipping = False
    for line in text.splitlines(keepends=True):
        section = SECTION_RE.match(line.strip())
        if section:
            name = section.group(1).strip()
            skipping = name.endswith(EXPORT_SUFFIX) and name != keep
        if not skipping:
            kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).lstrip("\n")


def write_private(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".credentials.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def cmd_prune(args):
    path = credentials_path(args)
    if not path.exists():
        return 0
    old_text = path.read_text(encoding="utf-8")
    new_text = prune_exported(old_text, args.keep)
    if new_text != old_text or (os.name == "posix" and (path.stat().st_mode & 0o777) != 0o600):
        write_private(path, new_text)
    return 0


# ---------------------------------------------------------------- cli


def build_parser():
    parser = helptext.ArgumentParser(prog="role", description=__doc__.splitlines()[0])
    parser.add_argument("--aws-config", help="padrão: AWS_CONFIG_FILE ou ~/.aws/config")
    commands = parser.add_subparsers(dest="command", required=True)
    parser.usage = "role <comando> [opções]"  # depois do add_subparsers: o nome dos subcomandos ("role sync") vem do prog

    def command(name, description=None):
        return commands.add_parser(name, description=description)

    sync_parser = command("sync", "Atualiza o config da AWS com os perfis das páginas do Confluence.")
    sync_parser.add_argument("-I", "--inactives", action="store_true",
                             help="inclui os projetos inativos (por padrão ficam de fora)")
    sync_parser.add_argument("-i", dest="inactives", action="store_true", help=argparse.SUPPRESS)  # o nome ate a 1.3
    sync_parser.add_argument("--cached", action="store_true", help=argparse.SUPPRESS)  # o role sso e o role console passam
    sync_parser.set_defaults(run=cmd_sync)
    cache_parser = command("cache-time", "Mostra ou muda de quanto em quanto tempo o role sso e o role console buscam "
                                         "no Confluence. Sem duração, mostra o tempo atual e, num terminal, deixa escolher.")
    cache_parser.add_argument("value", nargs="?", metavar="duração", help="sempre, 10m, 30m, 1h, 12h ou 24h (até 24 h)")
    cache_parser.set_defaults(run=cmd_cache_time)

    command("squads", "Escolhe de quais squads listar os perfis e sincroniza.").set_defaults(run=cmd_squads)
    setup_parser = command("setup", "Refaz o trecho inicial do config (sso-session e perfil base).")
    setup_parser.add_argument("-a", "--advanced", action="store_true", help="pergunta também os valores que usam o padrão")
    setup_parser.set_defaults(run=cmd_setup)
    command("status", "Até quando a credencial vale, se renova sozinha e quando foi o último sync.").set_defaults(run=cmd_status)
    command("browser", "Navegador do console e do login SSO, e como as contas abrem no console.").set_defaults(run=cmd_browser)
    preset_parser = command("preset", "Mostra, instala, atualiza ou remove o preset da empresa.")
    preset_parser.add_argument("source", nargs="?", metavar="origem", help="caminho, URL https ou repo.git#arquivo do TOML")
    preset_parser.add_argument("-u", "--update", action="store_true", help="busca de novo da origem em que foi instalado")
    preset_parser.add_argument("-r", "--remove", action="store_true", help="remove o preset instalado")
    preset_parser.add_argument("-y", "--yes", action="store_true", help="instala sem pedir confirmação")
    preset_parser.set_defaults(run=cmd_preset)
    notices = command(
        "notices",
        "Liga ou desliga os avisos da renovação automática: a linha \"Renovando as credenciais...\" e o fim da janela "
        "de 12 h. Vem desligado; as falhas sempre aparecem.",
    )
    notices.add_argument("state", nargs="?", choices=("on", "off"), metavar="on|off")
    notices.set_defaults(run=cmd_notices)
    command("open-console").set_defaults(run=cmd_open_console)
    command("token", "Troca o token do Confluence (testa antes de guardar).").set_defaults(run=cmd_token)
    doctor_parser = command("doctor", "Confere a instalação e a configuração e diz como consertar.")
    doctor_parser.add_argument("-f", "--fix", action="store_true", help="aplica os consertos automáticos")
    doctor_parser.add_argument("-o", "--online", action="store_true", help="testa o token no Confluence")
    doctor_parser.set_defaults(run=cmd_doctor)
    fix_parser = command("fix", "Conserta o que o doctor achou (também role -F ou role --fix). O que apaga ou reescreve "
                                "algo seu mostra o que vai mudar e pergunta antes, sem opção de pular a pergunta.")
    fix_parser.add_argument("-o", "--online", action="store_true", help="testa o token no Confluence")
    fix_parser.set_defaults(run=cmd_fix)
    yes_help = "não pergunta"
    uninstall_parser = command("uninstall", "Remove o que o roleroster criou nesta máquina: escolha o quê (a configuração, "
                                            "o shell, os arquivos da AWS, os logins do Granted, o Granted, a AWS CLI "
                                            "e o pacote). O config da AWS do roleroster sai inteiro, com a seção MANUAL.")
    uninstall_parser.add_argument("-y", "--yes", action="store_true", help="remove os itens marcados por padrão, sem perguntar")
    uninstall_parser.set_defaults(run=cmd_uninstall)
    clean_setup = command("clean-setup", "Apaga a configuração inteira (o .env, o preset, o token, o shell, os arquivos "
                                         "da AWS do roleroster, inclusive a seção MANUAL, e os logins do Granted) para "
                                         "começar do zero com role init. O pacote, o Granted e a AWS CLI ficam.")
    clean_setup.add_argument("-y", "--yes", action="store_true", help=yes_help)
    clean_setup.set_defaults(run=cmd_clean_setup)
    clean_cache = command("clean-cache", "Limpa a sessão compartilhada, as credenciais exportadas, o cache do sync e "
                                         "os logins guardados pelo Granted. O próximo role sso pede o login de novo; "
                                         "a configuração não muda.")
    clean_cache.add_argument("-y", "--yes", action="store_true", help=yes_help)
    clean_cache.set_defaults(run=cmd_clean_cache)

    save = command("session-save")
    save.add_argument("profile")
    save.add_argument("expiration", nargs="?", default="")
    save.add_argument("--renewed", action="store_true", help="renovacao: mantem a janela e a escolha de renovar")
    save.add_argument("--no-renew", action="store_true", help="desliga a renovacao automatica desta sessao")
    save.set_defaults(run=cmd_session_save)

    pick = command("pick")
    pick.add_argument("--inactives", action="store_true",
                      help="muda a dica quando nada e encontrado e vale para a nova busca no Confluence")
    pick.add_argument("terms", nargs="*")
    pick.add_argument("--list", action="store_true", help="só lista os que combinam, sem tela")
    pick.add_argument("--output", help="grava o nome escolhido neste arquivo em vez do stdout (o PowerShell usa)")
    pick.set_defaults(run=cmd_pick)

    prune = command("prune-exported")
    prune.add_argument("keep", nargs="?", default="")
    prune.add_argument("--credentials", help="padrão: AWS_SHARED_CREDENTIALS_FILE ou ~/.aws/credentials")
    prune.set_defaults(run=cmd_prune)
    return parser


def main(argv=None):
    confluence.load_env_file()  # AWS_CONFIG_FILE etc. escolhidos no onboarding
    args = build_parser().parse_args(argv)
    if args.command in ("sync", "squads", "setup"):
        console = ui.make_console()
        if not granted.executable() and console.interactive():  # sem terminal ninguem responde: o shell avisa depois
            granted_install.offer(console)
        adjusted = granted.ensure_settings()
        if adjusted:
            warn(f"Granted ajustado ({', '.join(adjusted)}).")
        if onboarding.reapply_browser():
            warn("Navegador gravado no Granted.")
    try:
        code = args.run(args)
    except (KeyboardInterrupt, EOFError):
        warn("\n" + ui.note_line("Cancelado. Nada da configuração foi gravado." if staging.discarded() else "Cancelado."))
        code = EXIT_CANCELLED
    return code


"""Preset: os valores de uma empresa, para o roleroster nao perguntar o que ela ja sabe.

Um arquivo TOML que a empresa distribui (um caminho, uma URL https ou um arquivo de um repositorio git).
`role preset <origem>` ou `role init --preset <origem>` copia para a pasta do roleroster e lembra a origem,
para `role preset --update` buscar de novo. Nada aqui e segredo: so URLs, nomes
e as convencoes das paginas do Confluence.

    name = "Acme"

    [aws]
    sso_start_url = "https://acme.awsapps.com/start"   # portal do IAM Identity Center
    sso_session = "acme-login"
    sso_region = "us-east-1"
    region = "us-east-1"
    base_profile = "ACME"            # perfil de onde saem os Switch Roles
    base_account_id = "123456789012"
    base_role = "AssumeRole"         # permission set do perfil base
    extra_role = "AdministratorAccess"  # permission set sugerido para perfis SSO extras

    [[aws.profiles]]                 # perfis SSO diretos que todos recebem (opcional, quantos quiser)
    name = "ACME---Sandbox"
    account_id = "210987654321"
    role = "AdministratorAccess"
    region = "us-east-1"             # opcional (padrao: a regiao dos perfis)

    [confluence]
    url = "https://acme.atlassian.net"
    root_id = "123456"               # pasta com uma pasta por squad
    role_section = "Switch Role"     # titulo da secao com o bloco de codigo
    inactive_prefix = "Inativ"       # paginas e pastas com este inicio de titulo ficam de fora
    cache = "12h"                    # de quanto em quanto tempo o role sso busca no Confluence ("sempre" = sem cache)

Todas as chaves sao opcionais. Os perfis de `[[aws.profiles]]` ficam num bloco proprio do config da AWS
que o sync reescreve a cada uso a partir da copia instalada: quem ja instalou o preset roda `role preset --update`
para receber uma mudanca. Um perfil escrito a mao com o mesmo nome vence.
"""
import difflib
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import paths, synccache

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9 e 3.10: o tomllib entrou no 3.11
    import tomli as tomllib

MAX_BYTES = 64 * 1024
FETCH_TIMEOUT = 10
GIT_TIMEOUT = 60
GIT_PROTOCOLS = "https:ssh"  # nada de file, git:// nem ext:: (o ext executa comandos)

# secao -> chave do arquivo -> chave canonica usada por settings.py
SCHEMA = {
    "aws": {
        "sso_start_url": "sso_start_url", "sso_session": "sso_session", "sso_region": "sso_region",
        "region": "region", "base_profile": "base_profile", "base_account_id": "base_account_id",
        "base_role": "base_role", "extra_role": "extra_role",
    },
    "confluence": {
        "url": "confluence_url", "root_id": "root_id", "role_section": "role_section", "inactive_prefix": "inactive_prefix",
        "cache": "sync_cache",
    },
}
URL_KEYS = ("sso_start_url", "confluence_url")
PROFILE_KEYS = ("name", "account_id", "role", "region")
NAME_RE = re.compile(r"[A-Za-z0-9_.@-]+")
ROLE_RE = re.compile(r"[\w+=,.@-]+")
REGION_RE = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")
MAX_PROFILES = 50


class PresetError(Exception):
    pass


def installed_path():
    return paths.home() / "preset.toml"


def source_path():
    return paths.home() / "preset.source"


def parse(text):
    """Texto TOML -> {"name", "values": {chave canonica: texto}, "profiles": [perfis], "ignored": [chaves desconhecidas]}."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise PresetError(f"o preset não é um TOML válido: {error}") from error
    values, ignored, profiles = {}, [], []
    for section, fields in data.items():
        if section == "name":
            continue
        if section not in SCHEMA or not isinstance(fields, dict):
            ignored.append(section)
            continue
        for key, value in fields.items():
            canonical = SCHEMA[section].get(key)
            if (section, key) == ("aws", "profiles"):
                profiles = parse_profiles(value)
            elif canonical is None:
                ignored.append(f"{section}.{key}")
            elif not isinstance(value, str):
                raise PresetError(f"{section}.{key} precisa ser um texto")
            elif value.strip():
                values[canonical] = value.strip()
    validate(values)
    check_profile_names(profiles, values.get("base_profile"))
    name = data.get("name")
    return {"name": name if isinstance(name, str) else "", "values": values, "profiles": profiles, "ignored": ignored}


def parse_profiles(items):
    """`[[aws.profiles]]` -> lista de {"name", "account_id", "role", "region"} (region pode ser vazio)."""
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise PresetError("aws.profiles precisa ser uma lista de tabelas: use [[aws.profiles]]")
    if len(items) > MAX_PROFILES:
        raise PresetError(f"aws.profiles aceita no máximo {MAX_PROFILES} perfis")
    profiles = []
    for index, item in enumerate(items, start=1):
        unknown = sorted(set(item) - set(PROFILE_KEYS))
        if unknown:
            raise PresetError(f"aws.profiles #{index}: chave desconhecida: {', '.join(unknown)}")
        fields = {key: item.get(key, "") for key in PROFILE_KEYS}
        if not all(isinstance(value, str) for value in fields.values()):
            raise PresetError(f"aws.profiles #{index}: todas as chaves precisam ser texto")
        fields = {key: value.strip() for key, value in fields.items()}
        label = fields["name"] or f"#{index}"
        if not NAME_RE.fullmatch(fields["name"]):
            raise PresetError(f"aws.profiles {label}: name precisa usar só letras, números e _ . @ -")
        if not re.fullmatch(r"\d{12}", fields["account_id"]):
            raise PresetError(f"aws.profiles {label}: account_id precisa ter 12 dígitos")
        if not ROLE_RE.fullmatch(fields["role"]):
            raise PresetError(f"aws.profiles {label}: role precisa ser o nome do permission set")
        if fields["region"] and not REGION_RE.fullmatch(fields["region"]):
            raise PresetError(f"aws.profiles {label}: region inválida")
        profiles.append(fields)
    return profiles


def check_profile_names(profiles, base_profile):
    seen = set()
    for profile in profiles:
        name = profile["name"]
        if name in seen:
            raise PresetError(f"aws.profiles: o nome {name} aparece duas vezes")
        if name == base_profile:
            raise PresetError(f"aws.profiles: {name} é o perfil base (base_profile)")
        seen.add(name)


def validate(values):
    for key in URL_KEYS:
        if key in values and not re.fullmatch(r"https://[^\s]+", values[key]):
            raise PresetError(f"{key} precisa ser uma URL https")
    if "base_account_id" in values and not re.fullmatch(r"\d{12}", values["base_account_id"]):
        raise PresetError("base_account_id precisa ter 12 dígitos")
    if "root_id" in values and not values["root_id"].isdigit():
        raise PresetError("root_id precisa ser numérico")
    if "sync_cache" in values:
        if synccache.parse_duration(values["sync_cache"]) is None:
            raise PresetError('confluence.cache precisa ser "sempre" ou uma duração até 24 h, como "30m" ou "12h"')
        values["sync_cache"] = synccache.canonical(values["sync_cache"])


def is_git_source(source):
    """`repo.git#arquivo`, `git@host:org/repo.git#arquivo` ou `ssh://...`: um arquivo dentro de um repositorio git."""
    repo = source.partition("#")[0]
    return repo.startswith(("git@", "ssh://")) or repo.endswith(".git")


def split_git_source(source):
    """`repo#arquivo[@ref]` -> (repo, arquivo, ref). Recusa o que o git leria como opcao ou sairia do repositorio."""
    repo, _, spec = source.partition("#")
    name, _, ref = spec.partition("@")
    if not name:
        raise PresetError("informe o arquivo depois do #, por exemplo git@github.com:empresa/presets.git#empresa.toml")
    if repo.startswith("-") or ref.startswith("-") or name.startswith(("-", "/")) or ".." in Path(name).parts or "::" in repo:
        raise PresetError("origem git inválida")
    return repo, name, ref


def _git_error(result, fallback):
    """As duas primeiras linhas do erro do git ("ERROR: Repository not found." e "fatal: ...")."""
    lines = [line.strip() for line in result.stderr.decode("utf-8", "replace").splitlines() if line.strip()]
    return " ".join(lines[:2])[:240].rstrip(".") if lines else fallback


def read_git(source):
    """Le o arquivo de um repositorio com o git da pessoa: as credenciais dela (SSH, keychain) valem, o roleroster nao as toca."""
    git = shutil.which("git")
    if not git:
        raise PresetError("o git não está instalado")
    repo, name, ref = split_git_source(source)
    env = {**os.environ, "GIT_ALLOW_PROTOCOL": GIT_PROTOCOLS}
    branch = ["--branch", ref] if ref else []
    with tempfile.TemporaryDirectory(prefix="roleroster-preset-") as tmp:
        clone = str(Path(tmp) / "repo")
        try:
            result = subprocess.run(
                [git, "clone", "--quiet", "--depth", "1", "--no-checkout", *branch, "--", repo, clone],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=GIT_TIMEOUT, check=False)
            if result.returncode:
                raise PresetError(
                    f"o git não conseguiu clonar o repositório: {_git_error(result, 'sem detalhes')}. "
                    "Confira com `git ls-remote <repositório>`. Se a sua chave SSH muda por pasta (includeIf gitdir), "
                    "o clone temporário não cai nela: use GIT_SSH_COMMAND ou um alias de host no ~/.ssh/config.")
            result = subprocess.run(
                [git, "-C", clone, "cat-file", "blob", f"HEAD:{name}"],
                env=env, capture_output=True, timeout=GIT_TIMEOUT, check=False)
        except (subprocess.TimeoutExpired, OSError) as error:
            raise PresetError(f"o git não respondeu: {error}") from error
    if result.returncode:
        raise PresetError(f"arquivo não encontrado no repositório: {name}")
    return result.stdout[: MAX_BYTES + 1]


def read_source(source):
    """Le o texto de um caminho, de uma URL https ou de um arquivo de repositorio git (no maximo 64 KB)."""
    if is_git_source(source):
        data = read_git(source)
    elif source.startswith("https://"):
        try:
            with urllib.request.urlopen(source, timeout=FETCH_TIMEOUT) as response:
                data = response.read(MAX_BYTES + 1)
        except (urllib.error.URLError, OSError) as error:
            raise PresetError(f"não consegui baixar o preset: {error}") from error
    elif source.startswith(("http://", "ftp://", "file://")):
        raise PresetError("use um caminho local, uma URL https ou um repositório git")
    else:
        path = Path(source).expanduser()
        if not path.is_file():
            raise PresetError(f"arquivo não encontrado: {source}")
        data = path.read_bytes()[: MAX_BYTES + 1]
    if len(data) > MAX_BYTES:
        raise PresetError("o preset é grande demais (limite de 64 KB)")
    try:
        return data.decode("utf-8").replace("\r\n", "\n")  # arquivo salvo no Windows: o TOML vale igual e a comparacao tambem
    except UnicodeDecodeError as error:
        raise PresetError("o preset precisa estar em UTF-8") from error


def describe(preset):
    """Linhas curtas do que o preset define, para o usuario conferir antes de aceitar."""
    values = preset["values"]
    labels = (("sso_start_url", "Portal SSO"), ("confluence_url", "Confluence"), ("base_profile", "Perfil base"),
              ("root_id", "Pasta raiz"), ("inactive_prefix", "Inativos começam com"))
    lines = [(label, values[key]) for key, label in labels if key in values]
    if "sync_cache" in values:
        lines.append(("Busca no Confluence", cache_label(values["sync_cache"])))
    if preset["profiles"]:
        lines.append(("Perfis SSO", ", ".join(profile["name"] for profile in preset["profiles"])))
    return lines or [("Valores", f"{len(values)} definidos")]


def cache_label(value):
    seconds = synccache.parse_duration(value)
    return "a cada uso (sem cache)" if not seconds else f"a cada {synccache.describe(seconds)}"


def install(source):
    """Valida e copia o preset para a pasta do roleroster e lembra a origem. Devolve o preset lido."""
    preset = install_text(read_source(source))
    remember_source(source)
    return preset


def remember_source(source):
    """Guarda de onde veio o preset (caminho absoluto, URL ou repo#arquivo), para o --update."""
    if not (is_git_source(source) or source.startswith("https://")):
        source = str(Path(source).expanduser().resolve())
    target = source_path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_text(source + "\n", encoding="utf-8")


def installed_source():
    """A origem do preset instalado, ou None se nao se sabe (instalado por versao antiga)."""
    try:
        return source_path().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def install_text(text):
    preset = parse(text)
    target = installed_path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix="preset.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, target)
    return preset


def remove():
    existed = installed_path().exists()
    installed_path().unlink(missing_ok=True)
    source_path().unlink(missing_ok=True)
    return existed


def load_installed():
    """Valores do preset instalado ({} se nao ha ou se esta quebrado: nunca derruba o comando)."""
    path = installed_path()
    if not path.is_file():
        return {}
    try:
        return parse(path.read_text(encoding="utf-8"))["values"]
    except (PresetError, OSError):
        return {}


def load_installed_profiles():
    """Perfis `[[aws.profiles]]` do preset instalado ([] se nao ha ou se esta quebrado)."""
    path = installed_path()
    if not path.is_file():
        return []
    try:
        return parse(path.read_text(encoding="utf-8"))["profiles"]
    except (PresetError, OSError):
        return []


def installed_text():
    try:
        return installed_path().read_text(encoding="utf-8")
    except OSError:
        return None


def show_changes(console, old, new, limit=40):
    """Mostra as linhas que mudaram entre o preset instalado e o novo (o que entra e o que sai)."""
    lines = [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
             if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    console.note("O que mudou:")
    for line in lines[:limit]:
        console.note(line)
    if len(lines) > limit:
        console.note(f"... e mais {len(lines) - limit} linhas")


class Change:
    """Um preset lido e aceito, ainda nao gravado (o `role init` so grava no fim, se nao for cancelado)."""

    def __init__(self, text, source, parsed, update=False):
        self.text, self.source, self.parsed, self.update = text, source, parsed, update

    @property
    def unchanged(self):
        return self.parsed is None


def prepare(console, source, assume_yes=False, update=False):
    """Le o preset, mostra o que ele define e pede confirmacao. Devolve um Change, ou None se a pessoa recusou.

    Nao grava nada (veja `apply`). O preset aponta o portal de login: ver o que ele define antes de aceitar protege
    de um preset desconhecido. Sem terminal, so aceita com assume_yes. Com `update`, busca de novo da mesma origem
    e mostra o que mudou em relacao ao instalado; se nada mudou, nao pergunta nada.
    """
    text = read_source(source)
    previous = installed_text() if update else None
    if previous == text:
        return Change(text, source, None, update)
    parsed = parse(text)
    console.summary(f"Preset {parsed['name']}" if parsed["name"] else "Preset", describe(parsed))
    if parsed["ignored"]:
        console.note(f"Ignorado (esta versão não conhece): {', '.join(parsed['ignored'])}")
    if previous is not None:
        show_changes(console, previous, text)
    if not assume_yes:
        if not console.interactive():
            raise PresetError("sem terminal para confirmar; use --yes")
        if not console.confirm("Atualizar o preset?" if update else "Instalar este preset?"):
            return None
    return Change(text, source, parsed, update)


def apply(console, change):
    """Grava o preset aceito em `prepare` e lembra a origem."""
    if change.unchanged:
        console.ok("O preset já está atualizado")
        return
    install_text(change.text)
    remember_source(change.source)
    name = change.parsed["name"]
    console.ok(("Preset atualizado" if change.update else "Preset instalado") + (f": {name}" if name else ""))


def install_with_confirmation(console, source, assume_yes=False, update=False):
    """`prepare` e `apply` de uma vez. Devolve True se instalou (ou se ja estava atualizado)."""
    change = prepare(console, source, assume_yes=assume_yes, update=update)
    if change is None:
        return False
    apply(console, change)
    return True

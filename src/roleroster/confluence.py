"""Leitura dos perfis de switchRole que ficam no Confluence.

Cada pagina de cliente tem uma secao (por padrao "Switch Role"; configuravel no preset) com um
bloco de codigo no formato da extensao AWS Extend Switch Roles:

    [nome-do-perfil]
    aws_account_id=123456789012
    role_name=nome-do-role
    region=us-east-1

Este modulo so le o Confluence. Quem escreve no ~/.aws/config e o
sync_aws_config.py.

Configuracao (arquivo .env na pasta do roleroster, ver paths.py; variaveis ja
exportadas no shell tem prioridade):
  CONFLUENCE_BASE_URL    ex.: https://suaempresa.atlassian.net
  CONFLUENCE_EMAIL       email da conta Atlassian
  CONFLUENCE_TOKEN       API token (id.atlassian.com > Security > API tokens); normalmente
                         fica no cofre do sistema (vault.py) e esta variavel so existe
                         onde nao ha cofre
  CONFLUENCE_ROOT_ID     pasta com uma pasta por squad
  CONFLUENCE_SQUAD_IDS   ids das pastas de squad escolhidas, separados por virgula

O onboarding.py pergunta e grava o que estiver faltando no primeiro uso.
"""
import base64
import html
import http.client
import json
import os
import re
import socket
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from html.parser import HTMLParser

from . import paths, settings, staging, vault

ENV_PATH = paths.env_file()
REQUEST_TIMEOUT = 30  # segundos; quem chama no terminal reduz
BODY_BATCH = 50  # paginas por requisicao ao baixar o corpo
RETRY_STATUSES = (429, 502, 503, 504)  # limite de requisicoes e falhas passageiras do servidor
MAX_RETRIES = 2
RETRY_BACKOFF = (1, 2)  # segundos entre as tentativas, quando o Confluence nao diz quanto esperar
RETRY_WAIT_CAP = 3  # o Confluence pedindo mais que isto falha na hora: tem alguem esperando no terminal

CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
CODE_BODY_TAG = "ac:plain-text-body"

# Chaves que o script guarda. Qualquer outra (external_id, senhas) e descartada.
KEEP_KEYS = {
    "role_arn",
    "aws_account_id",
    "role_name",
    "source_profile",
    "region",
    "color",
    "granted_color",
    "mfa_serial",
}


class ConfluenceError(Exception):
    """Falha esperada ao falar com o Confluence (config, rede, permissao)."""


class ConfluenceAuthError(ConfluenceError):
    """O Confluence recusou as credenciais (token expirado, revogado ou errado)."""


def unwrap_cdata(storage_html):
    """Troca `<![CDATA[x]]>` por x escapado.

    O HTMLParser trata CDATA de formas diferentes conforme a versao do Python.
    Escapar antes deixa o texto chegar sempre por handle_data.
    """
    return CDATA_RE.sub(lambda m: html.escape(m.group(1), quote=False), storage_html)


def parse_profiles(text):
    """Le texto no formato INI e devolve um dict por perfil."""
    profiles = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip()
            if name.lower().startswith("profile "):
                name = name[len("profile "):].strip()
            current = {"profile": name}
            profiles.append(current)
            continue
        key, sep, value = line.partition("=")
        key = key.strip().lower()
        if current is not None and sep and key in KEEP_KEYS:
            current[key] = value.strip()
    return profiles


def with_role_arn(profile):
    """Completa role_arn a partir de aws_account_id e role_name, se faltar."""
    if "role_arn" not in profile and {"aws_account_id", "role_name"} <= profile.keys():
        profile = {
            **profile,
            "role_arn": f"arn:aws:iam::{profile['aws_account_id']}:role/{profile['role_name']}",
        }
    return profile


def role_section_re():
    """Titulo da secao com os perfis. O padrao ("Switch Role") tambem aceita "switch-role" e "switchrole"."""
    text = settings.get("role_section")
    if text.lower().replace(" ", "") in ("switchrole", "switch-role"):
        pattern = r"switch\s*-?\s*role"
    else:
        pattern = r"\s+".join(map(re.escape, text.split()))
    return re.compile(pattern, re.IGNORECASE)


def inactive_re():
    """Titulos que marcam projeto encerrado. Sem prefixo configurado, nada e inativo."""
    prefix = settings.get("inactive_prefix").strip()
    return re.compile(rf"^\s*{re.escape(prefix)}", re.IGNORECASE) if prefix else None


class SwitchRoleParser(HTMLParser):
    """Le os blocos de codigo que aparecem depois da mencao a "Switch Role".

    A mencao pode estar num titulo, em negrito ou no titulo de uma macro
    expand, entao o parser nao depende da tag. Depois dela, so conta bloco de
    codigo cujos perfis tenham role_arn (ou aws_account_id e role_name).
    Nao guarda o corpo da pagina.
    """

    def __init__(self, section_re=None):
        super().__init__(convert_charrefs=True)
        self.section_re = section_re or role_section_re()
        self.profiles = []
        self.section_found = False
        self.code_blocks = 0
        self.ignored_blocks = 0
        self._armed = False
        self._in_code = False
        self._code_buf = []

    def handle_starttag(self, tag, attrs):
        if tag == CODE_BODY_TAG:
            self._in_code = True
            self._code_buf = []

    def handle_endtag(self, tag):
        if tag == CODE_BODY_TAG and self._in_code:
            self._in_code = False
            if self._armed:
                self._add_block("".join(self._code_buf))

    def handle_data(self, data):
        if self._in_code:
            self._code_buf.append(data)
        elif self.section_re.search(data):
            self._armed = True
            self.section_found = True

    def _add_block(self, text):
        completed = [with_role_arn(p) for p in parse_profiles(text)]
        found = [p for p in completed if "role_arn" in p]
        if found:
            self.code_blocks += 1
            self.profiles.extend(found)
        else:
            self.ignored_blocks += 1


def extract_switch_roles(storage_html, section_re=None):
    """`section_re`: o titulo da secao ja compilado (o sync compila uma vez para todas as paginas)."""
    parser = SwitchRoleParser(section_re)
    parser.feed(unwrap_cdata(storage_html))
    parser.close()
    return parser


def load_env_file(path=ENV_PATH):
    """Carrega KEY=VALUE do .env sem sobrescrever o que ja esta no ambiente.

    Aceita o prefixo `export` e ignora qualquer linha que nao seja atribuicao.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):]
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", key):
            continue
        os.environ.setdefault(key, value.strip().strip("'\""))


def get_token():
    """O token vem da variavel de ambiente (que inclui o .env) ou do cofre do sistema."""
    return os.environ.get("CONFLUENCE_TOKEN") or vault.get_token()


def require_config():
    """Devolve (base_url, cabecalho de autenticacao) ou levanta ConfluenceError."""
    base = os.environ.get("CONFLUENCE_BASE_URL", "").rstrip("/")
    email = os.environ.get("CONFLUENCE_EMAIL", "")
    token = get_token()
    missing = [
        name
        for name, value in (
            ("CONFLUENCE_BASE_URL", base),
            ("CONFLUENCE_EMAIL", email),
            ("CONFLUENCE_TOKEN", token),
        )
        if not value
    ]
    if missing:
        raise ConfluenceError("faltando no .env: " + ", ".join(missing))
    return base, basic_auth(email, token)


def basic_auth(email, token):
    return base64.b64encode(f"{email}:{token}".encode()).decode()


def check_credentials(base, email, token):
    """Chamada leve que prova que e-mail e token funcionam. Levanta se nao."""
    api_get(f"{base}/wiki/rest/api/user/current", basic_auth(email, token))


def _request(url, auth):
    return urllib.request.Request(
        url, headers={"Authorization": f"Basic {auth}", "Accept": "application/json"}
    )


def _credentials_work(url, auth):
    """True se e-mail e token funcionam (um 403 entao e falta de permissao de verdade).

    Em caso de duvida (rede, erro do servidor) devolve True, para nao pedir token
    a quem nao tem problema de token.
    """
    parts = urllib.parse.urlparse(url)
    probe = f"{parts.scheme}://{parts.netloc}/wiki/rest/api/user/current"
    try:
        with urllib.request.urlopen(_request(probe, auth), timeout=REQUEST_TIMEOUT):
            return True
    except urllib.error.HTTPError as error:
        error.close()
        return error.code not in (401, 403)
    except (OSError, http.client.HTTPException):  # URLError e TimeoutError sao OSError
        return True


def network_reason(error):
    """Causa legivel de uma falha de rede. O urllib embrulha a de verdade em `reason`."""
    reason = getattr(error, "reason", error)
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
        return ("certificado do servidor não confiável; numa rede com inspeção de TLS, "
                "aponte SSL_CERT_FILE para o certificado da empresa")
    if isinstance(reason, socket.gaierror):
        return "endereço não encontrado; confira a URL e a rede (VPN?)"
    if isinstance(reason, TimeoutError):
        return f"sem resposta em {REQUEST_TIMEOUT} s"
    if isinstance(reason, ConnectionRefusedError):
        return "conexão recusada"
    if isinstance(reason, (http.client.HTTPException, ConnectionError)):
        return "a conexão caiu no meio da resposta"
    text = str(reason).strip()
    return text[:160] if text else type(reason).__name__


def retry_wait(error, attempt):
    """Segundos a esperar antes de repetir a requisicao (429 e 5xx passageiros), ou None para desistir agora.

    Respeita o Retry-After em segundos; se ele pede mais que RETRY_WAIT_CAP, desiste (a pessoa esta esperando).
    """
    if error.code not in RETRY_STATUSES or attempt >= MAX_RETRIES:
        return None
    header = str((error.headers or {}).get("Retry-After") or "").strip()
    if header.isdigit():
        return int(header) if int(header) <= RETRY_WAIT_CAP else None
    return RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)]


def _http_error(error, url, auth):
    """O ConfluenceError certo para uma resposta HTTP de erro.

    O Confluence Cloud responde 403 (nao 401) para token invalido, expirado ou
    e-mail errado, e tambem para falta de permissao. Por isso, num 403, uma
    chamada leve a user/current separa os dois casos: se ela tambem falha, sao
    credenciais ruins (ConfluenceAuthError); se funciona, e permissao.
    """
    probing_credentials = urllib.parse.urlparse(url).path.endswith("/user/current")
    if error.code == 401 or (error.code == 403 and (probing_credentials or not _credentials_work(url, auth))):
        return ConfluenceAuthError("o Confluence recusou o e-mail ou o token (expirado, revogado ou errado)")
    if error.code == 403:
        return ConfluenceError("sem permissão para ler esse conteúdo (HTTP 403)")
    if error.code == 429:
        return ConfluenceError("o Confluence limitou as requisições (HTTP 429); tente de novo em alguns minutos")
    return ConfluenceError(f"o Confluence respondeu HTTP {error.code}")


def _read_json(response):
    try:
        return json.load(response)
    except ValueError:  # JSONDecodeError e UnicodeDecodeError
        raise ConfluenceError(
            "o Confluence respondeu algo que não é JSON (um proxy ou a página de login da rede no caminho?)"
        ) from None


def api_get(url, auth):
    """GET na API do Confluence. Toda falha vira ConfluenceError (o sync avisa e segue), nunca um traceback.

    429 e 5xx passageiros tem ate MAX_RETRIES novas tentativas, com espera curta.
    """
    attempt = 0
    while True:
        try:
            with urllib.request.urlopen(_request(url, auth), timeout=REQUEST_TIMEOUT) as response:
                return _read_json(response)
        except urllib.error.HTTPError as error:
            wait = retry_wait(error, attempt)
            error.close()
            if wait is None:
                raise _http_error(error, url, auth) from None
            attempt += 1
            time.sleep(wait)
        except (OSError, http.client.HTTPException) as error:  # URLError, timeout, conexao cortada no meio
            raise ConfluenceError(f"sem conexão com o Confluence: {network_reason(error)}") from None


def is_inactive_page(page):
    """Projeto encerrado: a pagina, ou uma pasta/pagina acima dela, comeca com o prefixo de inativos
    da configuracao (ex.: "Inativ"). Sem prefixo configurado, nenhuma pagina e inativa."""
    return _matches_inactive(page, inactive_re())


def _matches_inactive(page, pattern):
    if pattern is None:
        return False
    titles = [page.get("title") or ""] + [(a or {}).get("title") or "" for a in page.get("ancestors") or []]
    return any(pattern.match(title) for title in titles)


def field(item, *path):
    """item[path[0]][path[1]]... de uma resposta do Confluence, ou ConfluenceError se a resposta veio num formato
    inesperado (um proxy no caminho, uma mudanca da API)."""
    value = item
    try:
        for key in path:
            value = value[key]
    except (KeyError, TypeError, IndexError):
        raise ConfluenceError(f"resposta inesperada do Confluence (sem {'.'.join(path)})") from None
    return value


def search_pages(base, auth, cql, expand=""):
    """Percorre a busca CQL seguindo a paginacao do Confluence."""
    query = {"cql": cql, "limit": 100}
    if expand:
        query["expand"] = expand
    url = f"{base}/wiki/rest/api/content/search?{urllib.parse.urlencode(query)}"
    while url:
        data = api_get(url, auth)
        results = field(data, "results")
        if not isinstance(results, list):
            raise ConfluenceError("resposta inesperada do Confluence (results não é uma lista)")
        yield from results
        links = data.get("_links") if isinstance(data, dict) else None
        next_path = links.get("next") if isinstance(links, dict) else None
        url = f"{base}/wiki{next_path}" if next_path else None


def parse_ids(text):
    """Ids numericos separados por virgula. Qualquer outra coisa e descartada."""
    return [part for part in re.split(r"[,\s]+", text or "") if part.isdigit()]


def list_folders(base, auth, parent_id):
    """Pastas filhas diretas de parent_id (um squad por pasta), em ordem alfabetica."""
    cql = f"parent = {int(parent_id)} and type = folder"
    folders = [{"id": field(r, "id"), "title": field(r, "title")} for r in search_pages(base, auth, cql)]
    return sorted(folders, key=lambda f: str(f["title"]).lower())


def fetch_candidates(base, auth, squad_ids, include_inactive=False, page_cache=None):
    """Le os perfis das paginas dos squads e devolve (perfis, contadores).

    Primeiro lista as paginas sem corpo (so titulos, ancestrais e versao). Depois baixa
    o corpo apenas das que interessam: as de projetos inativos so entram com
    include_inactive, e sao a maior parte das paginas.

    `page_cache` ({id: {"version", "profiles", "section", "blocks", "ignored"}}, o que o sync anterior leu): a pagina
    com a mesma versao reaproveita o que foi lido, e so o corpo das que mudaram e baixado. Toda edicao no
    Confluence cria uma versao nova. O dict e atualizado no lugar e sai so com as paginas listadas agora.
    """
    ids = parse_ids(",".join(squad_ids))
    if not ids:
        raise ConfluenceError("nenhum squad selecionado (rode: role squads)")
    cache = page_cache if page_cache is not None else {}
    section = role_section_re()  # uma vez por sync, e nao uma por pagina (cada leitura relia o preset)
    inactive_pattern = inactive_re()
    stats = Counter()
    listed = search_pages(base, auth, f"type = page and ancestor in ({', '.join(ids)})", "ancestors,version")
    seen, wanted = set(), {}
    for page in listed:
        page_id = str(field(page, "id"))
        seen.add(page_id)
        stats["listed"] += 1
        inactive = _matches_inactive(page, inactive_pattern)
        stats["inactive_pages"] += inactive
        if inactive and not include_inactive:
            stats["inactive_skipped"] += 1
        else:
            wanted[page_id] = (page, inactive, field(page, "version", "number"))

    stale = [page_id for page_id, (_, _, version) in wanted.items() if (cache.get(page_id) or {}).get("version") != version]
    for start in range(0, len(stale), BODY_BATCH):
        batch = stale[start:start + BODY_BATCH]
        for body_page in search_pages(base, auth, f"type = page and id in ({', '.join(batch)})", "body.storage"):
            page_id = str(field(body_page, "id"))
            if page_id not in wanted:
                continue
            result = extract_switch_roles(field(body_page, "body", "storage", "value"), section)
            cache[page_id] = {"version": wanted[page_id][2], "profiles": result.profiles, "section": result.section_found,
                              "blocks": result.code_blocks, "ignored": result.ignored_blocks}
    stats["reused"] = len(wanted) - len(stale)

    candidates = []
    for page_id, (page, inactive, version) in wanted.items():
        entry = cache.get(page_id)
        if not entry or entry.get("version") != version:
            continue  # o corpo nao veio (a pagina sumiu entre as duas buscas): fica de fora desta vez
        stats["scanned"] += 1
        stats["with_section"] += bool(entry.get("section"))
        stats["with_profiles"] += bool(entry.get("profiles"))
        stats["blocks"] += entry.get("blocks", 0)
        stats["ignored"] += entry.get("ignored", 0)
        for profile in entry.get("profiles") or []:
            candidates.append({"page_id": page_id, "page_title": field(page, "title"), "page_version": version,
                               "inactive": inactive, **profile})
    for page_id in set(cache) - seen:
        del cache[page_id]
    return candidates, stats


# ---------------------------------------------------------------- .env


def _env_key(line):
    """Nome da variavel de uma linha do .env, ou None se nao for atribuicao."""
    text = line.strip()
    if text.startswith("export "):
        text = text[len("export "):]
    key, sep, _ = text.partition("=")
    key = key.strip()
    return key if sep and re.fullmatch(r"[A-Z_][A-Z0-9_]*", key) else None


def read_env_file(path=ENV_PATH):
    """{chave: valor} do .env, sem tocar no ambiente ({} se ele nao existe)."""
    values = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        key = _env_key(line)
        if key:
            values[key] = line.split("=", 1)[1].strip().strip("'\"")
    return values


def save_env(updates, remove=(), path=ENV_PATH):
    """Grava variaveis no .env (permissao 600) e tambem no ambiente deste processo.

    Troca o valor onde a variavel ja existe, acrescenta o que for novo e apaga
    as de `remove`. O resto do arquivo fica como esta. Dentro de uma configuracao em
    passos (staging.transaction) so muda o ambiente: o arquivo e gravado no fim.
    """
    transaction = staging.active()
    if transaction is not None:
        transaction.stage_env(path, updates, remove)
        os.environ.update(updates)
        for key in remove:
            os.environ.pop(key, None)
        return
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    written = set()
    result = []
    for line in lines:
        key = _env_key(line)
        if key in remove:
            continue
        if key in updates:
            result.append(f"{key}={updates[key]}")
            written.add(key)
        else:
            result.append(line.strip() if key else line)
    result += [f"{key}={value}" for key, value in updates.items() if key not in written]

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # primeira execucao: a pasta ainda nao existe
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(result) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    os.environ.update(updates)
    for key in remove:
        os.environ.pop(key, None)

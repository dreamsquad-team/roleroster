"""Cache do sync com o Confluence, para o `role sso` e o `role console` nao buscarem tudo a cada uso.

Dois arquivos na pasta de estado (ver paths.py), os dois so com o que ja esta no config da AWS:

  sync.json   quando foi o ultimo sync que leu o Confluence, com qual configuracao (a chave) e quantos perfis
              trouxe; e o que aconteceu no ultimo `role sso` (usou o cache, buscou ou falhou)
  pages.json  o que cada pagina tinha na ultima leitura, pela versao: o sync seguinte so baixa o corpo
              das paginas que mudaram

O tempo do cache vem de ROLEROSTER_SYNC_CACHE (o onboarding pergunta; `role cache-time` muda) ou do preset:
"sempre" (busca a cada uso, sem cache), "10m", "30m", "1h", "12h" ou "24h". Qualquer `<n>m` ou `<n>h` ate 24 h vale.

A chave junta tudo o que muda o resultado (Confluence, squads, -i, perfil base, arquivo de config, preset e a
versao do roleroster): mudar qualquer um deles faz o proximo `role sso` buscar de novo, sem codigo a mais.
Um arquivo quebrado ou de outra versao vale como "sem cache": nunca derruba o comando.
"""
import hashlib
import json
import os
import re
import tempfile
import time

from . import __version__, paths

CHOICES = (  # (valor gravado, segundos, rotulo da pergunta, dica)
    ("sempre", 0, "A cada uso", "sem cache"),
    ("10m", 600, "10 min", ""),
    ("30m", 1800, "30 min", ""),
    ("1h", 3600, "1 h", ""),
    ("12h", 12 * 3600, "12 h", "recomendado"),
    ("24h", 24 * 3600, "24 h", ""),
)
DEFAULT = "12h"
MAX_SECONDS = 24 * 3600
NO_CACHE_WORDS = ("sempre", "0", "off", "nunca", "nenhum")
DURATION_RE = re.compile(r"(\d+)\s*(m|min|h)")
RECENT_RESULT = 120  # s: o `pick` so trata o resultado do sync como "deste role sso" se ele e mais novo que isto
FORMAT = 1


def parse_duration(text):
    """Segundos de cache de "12h", "30m", "sempre"... None se o texto nao for uma duracao valida."""
    text = (text or "").strip().lower()
    if text in NO_CACHE_WORDS:
        return 0
    match = DURATION_RE.fullmatch(text)
    if not match:
        return None
    seconds = int(match.group(1)) * (3600 if match.group(2) == "h" else 60)
    return seconds if 0 < seconds <= MAX_SECONDS else None


def seconds_or_default(text):
    """Segundos de cache de `text`; um valor estragado (editado a mao no .env) vale como o padrao."""
    seconds = parse_duration(text)
    return parse_duration(DEFAULT) if seconds is None else seconds


def describe(seconds):
    """Texto curto para mensagens: "12 h", "10 min" ou "sem cache"."""
    if not seconds:
        return "sem cache"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    return f"{seconds // 60} min"


def canonical(text):
    """O valor que vai para o .env: "sempre", "<n>m" ou "<n>h". None se invalido."""
    seconds = parse_duration(text)
    if seconds is None:
        return None
    if seconds == 0:
        return "sempre"
    return f"{seconds // 3600}h" if seconds % 3600 == 0 else f"{seconds // 60}m"


def make_key(**parts):
    """Hash do que muda o resultado do sync (os valores precisam ser serializaveis em JSON)."""
    payload = json.dumps({**parts, "version": __version__}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- arquivos


def state_path():
    return paths.state_dir() / "sync.json"


def pages_path():
    return paths.state_dir() / "pages.json"


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("format") == FORMAT else {}


def _write(path, data):
    """Grava atomico e privado (o conteudo e o mesmo do config da AWS, mas nao precisa ser lido por outros)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({**data, "format": FORMAT}, handle, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _safe_write(path, data):
    """O cache nunca derruba o comando: sem como gravar (disco cheio, permissao), segue sem ele."""
    try:
        _write(path, data)
    except OSError:
        pass


def load_state():
    return _read(state_path())


def fresh(key, ttl, now=None):
    """O estado do ultimo sync, se ele e desta configuracao e mais novo que `ttl` segundos. Senao None."""
    if not ttl:
        return None
    state = load_state()
    now = time.time() if now is None else now
    at = state.get("at")
    if state.get("key") != key or not isinstance(at, (int, float)) or not 0 <= now - at < ttl:
        return None
    return state


def remember(key, profiles, now=None):
    """Registra um sync que leu o Confluence com sucesso."""
    now = int(time.time() if now is None else now)
    state = load_state()
    state.update({"key": key, "at": now, "profiles": profiles, "last": {"result": "fetch", "time": now}})
    _safe_write(state_path(), state)


def note_result(result, now=None):
    """Registra o que o ultimo sync fez: "cache" (usou o cache), "fetch" (buscou) ou "failed"."""
    now = int(time.time() if now is None else now)
    state = load_state()
    state["last"] = {"result": result, "time": now}
    _safe_write(state_path(), state)


def served_from_cache(now=None):
    """True se o sync deste `role sso` (o mais recente, de agora ha pouco) usou o cache."""
    last = load_state().get("last") or {}
    now = time.time() if now is None else now
    moment = last.get("time")
    return last.get("result") == "cache" and isinstance(moment, (int, float)) and 0 <= now - moment < RECENT_RESULT


def last_fetch():
    """Epoch do ultimo sync que leu o Confluence, ou None."""
    at = load_state().get("at")
    return at if isinstance(at, (int, float)) else None


def clear():
    """Esquece quando foi o ultimo sync (o proximo `role sso` busca). O cache das paginas continua valendo."""
    state = load_state()
    if "at" in state or "key" in state:
        state.pop("at", None)
        state.pop("key", None)
        _safe_write(state_path(), state)


def load_pages(context):
    """{id da pagina: o que ela tinha} do ultimo sync, se ele foi com o mesmo `context` (Confluence, secao, versao)."""
    data = _read(pages_path())
    pages = data.get("pages")
    return dict(pages) if data.get("context") == context and isinstance(pages, dict) else {}


def save_pages(context, pages):
    _safe_write(pages_path(), {"context": context, "pages": pages})


def context_for(base_url, role_section):
    """O que precisa ser igual para o cache das paginas valer (a versao entra porque a leitura pode mudar)."""
    return {"base": base_url, "role_section": role_section, "version": __version__}

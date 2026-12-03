"""Configuracao em rascunho: a configuracao em passos so grava no fim.

Dentro de `with staging.transaction():`, o que a configuracao grava (o .env, o config da AWS, o token do
Confluence e o navegador do Granted) fica em memoria, e as leituras de dentro do bloco ja enxergam o que foi
respondido. Se o bloco termina normal, tudo e gravado de uma vez. Se for cancelado (Ctrl-C) ou falhar no meio,
nada e gravado e as variaveis de ambiente deste processo voltam ao que eram: uma configuracao interrompida nao
deixa meio .env nem um perfil base com uma resposta que a proxima tentativa nao pergunta de novo.

Uma transacao aberta dentro de outra se junta a ela (quem abriu a de fora grava).
"""
import contextlib
import os
from pathlib import Path

_active = None
_discarded = False


class Transaction:
    def __init__(self):
        self.env = {}  # caminho do .env -> {"updates": {...}, "remove": set()}
        self.files = {}  # caminho -> texto completo do arquivo
        self.actions = []  # funcoes que rodam depois de gravar os arquivos (cofre, Granted, mensagens)

    def stage_env(self, path, updates, remove):
        change = self.env.setdefault(_key(path), {"updates": {}, "remove": set()})
        for key, value in updates.items():
            change["updates"][key] = value
            change["remove"].discard(key)
        for key in remove:
            change["updates"].pop(key, None)
            change["remove"].add(key)

    def pending(self):
        return bool(self.env or self.files or self.actions)

    def commit(self):
        from . import awsconfig, confluence

        for path, text in self.files.items():
            awsconfig.write_atomic(path, text)
        for path, change in self.env.items():
            confluence.save_env(change["updates"], remove=tuple(change["remove"]), path=path)
        for action in self.actions:
            action()


def _key(path):
    return Path(path).expanduser().absolute()


def active():
    """A transacao aberta, ou None (fora dela, tudo e gravado na hora)."""
    return _active


def discarded():
    """True se a ultima transacao foi desfeita com algo ainda por gravar (para a mensagem de cancelamento)."""
    return _discarded


def _restore(snapshot):
    for key in [key for key in os.environ if key not in snapshot]:
        del os.environ[key]
    for key, value in snapshot.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


@contextlib.contextmanager
def transaction():
    global _active, _discarded
    if _active is not None:
        yield _active
        return
    current, snapshot = Transaction(), dict(os.environ)
    _active, _discarded = current, False
    try:
        yield current
    except BaseException:
        _active = None
        _discarded = current.pending()
        _restore(snapshot)
        raise
    _active = None
    current.commit()


# ---------------------------------------------------------------- arquivos


def read_text(path):
    """O texto que o arquivo tera ao fim da transacao ("" se ele nao existe e nada foi escrito)."""
    if _active is not None and _key(path) in _active.files:
        return _active.files[_key(path)]
    path = Path(path)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def exists(path):
    return (_active is not None and _key(path) in _active.files) or Path(path).exists()


def write_text(path, text):
    """Grava o arquivo (atomico), ou guarda para o fim da transacao."""
    if _active is not None:
        _active.files[_key(path)] = text
        return
    from . import awsconfig

    awsconfig.write_atomic(Path(path), text)


def defer(action):
    """Roda `action` agora, ou no fim da transacao, depois de gravar os arquivos."""
    if _active is not None:
        _active.actions.append(action)
    else:
        action()

"""Conserto: o ~/.aws/credentials esconde um perfil do config do roleroster.

O Granted le o ~/.aws/credentials padrao mesmo com AWS_SHARED_CREDENTIALS_FILE apontando para outro arquivo
(testado no Granted 0.40.0, inclusive com o valor /dev/null). Uma secao desse arquivo com o nome de um perfil do
config e com role_arn, source_profile, credential_process ou sso_session vence a do config. Quem usava o awscli antes
do roleroster costuma ter uma assim, e o `role sso` falha com "failed to get shared config profile".

Uma secao so com chaves de acesso (aws_access_key_id e aws_secret_access_key) nao entra: nos testes ela nao
atrapalhou o login. O conserto tira a secao do arquivo, depois de guardar uma copia, e so com a resposta "sim".
"""
import datetime
import functools
import os
import re
import tempfile
from pathlib import Path

from .base import OK, WARN, Result

SECTION = re.compile(r"^\s*\[\s*([^\]]+?)\s*\]")
PROFILE_SECTION = re.compile(r"^\s*\[\s*profile\s+([^\]]+?)\s*\]")
DEFAULT_SECTION = re.compile(r"^\s*\[\s*default\s*\]")
RESOLVING_KEYS = ("role_arn", "source_profile", "credential_process", "sso_session")


def default_file():
    """O ~/.aws/credentials de sempre, que o Granted le sem olhar para AWS_SHARED_CREDENTIALS_FILE."""
    return Path.home() / ".aws" / "credentials"


def shown(path):
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text.startswith(home) else text


def read_sections(text):
    """[(nome, primeira linha, ultima linha + 1, chaves)] de cada secao do arquivo."""
    sections = []
    lines = text.splitlines()
    for number, line in enumerate(lines):
        match = SECTION.match(line)
        if match:
            sections.append([match.group(1), number, len(lines), set()])
            if len(sections) > 1:
                sections[-2][2] = number
        elif sections and "=" in line and not line.lstrip().startswith(("#", ";")):
            sections[-1][3].add(line.split("=", 1)[0].strip().lower())
    return [tuple(section) for section in sections]


def config_profiles(text):
    """Os nomes de perfil que o config define: `[profile X]` e `[default]`."""
    names = set()
    for line in text.splitlines():
        match = PROFILE_SECTION.match(line)
        if match:
            names.add(match.group(1))
        elif DEFAULT_SECTION.match(line):
            names.add("default")
    return names


def shadows(config=None):
    """Os nomes das secoes do credentials padrao que redefinem um perfil do config, na ordem do arquivo.

    None quando nao ha o que comparar (sem config do roleroster ou sem ~/.aws/credentials).
    """
    config = Path(config or os.environ.get("AWS_CONFIG_FILE") or "").expanduser()
    credentials = default_file()
    if not config.is_file() or not credentials.is_file():
        return None
    profiles = config_profiles(config.read_text(encoding="utf-8"))
    found = []
    for name, _, _, keys in read_sections(credentials.read_text(encoding="utf-8")):
        if name in profiles and keys & set(RESOLVING_KEYS) and name not in found:
            found.append(name)
    return found


def check():
    try:
        found = shadows()
    except (OSError, UnicodeDecodeError):  # arquivo sem permissao ou binario: nao e o que este conserto resolve
        return []
    credentials = shown(default_file())
    if found is None:
        return []
    if not found:
        return [Result(OK, f"O {credentials} não esconde nenhum perfil do config")]
    return [
        Result(
            WARN,
            f"O {credentials} define o perfil {name}, e o Granted usa essa definição no lugar da do config",
            "role fix tira essa seção (pergunta antes e guarda uma cópia do arquivo)",
            fix=functools.partial(remove_section, name),
            destructive=True,
            plan=[
                f"Tira a seção [{name}] do {credentials}. Nenhum outro perfil muda.",
                f"Guarda antes uma cópia do arquivo em {credentials}.bak-<data e hora>, só para você.",
            ],
        )
        for name in found
    ]


def write_private(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".credentials.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def backup_path(path):
    stamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    candidate = path.with_name(f"{path.name}.bak-{stamp}")
    number = 1
    while candidate.exists():
        number += 1
        candidate = path.with_name(f"{path.name}.bak-{stamp}-{number}")
    return candidate


def cut_sections(text, name):
    """O texto sem as secoes `name` (e sem as linhas de cada uma); o resto fica como estava."""
    lines = text.splitlines(keepends=True)
    dropped = set()
    for section, start, end, _ in read_sections(text):
        if section == name:
            dropped.update(range(start, end))
    kept = "".join(line for number, line in enumerate(lines) if number not in dropped)
    return re.sub(r"\n{3,}", "\n\n", kept).lstrip("\n")


def remove_section(name):
    """Guarda uma copia do credentials e tira dele a secao `name`. Devolve o que fez (sem mostrar valores)."""
    path = default_file()
    text = path.read_text(encoding="utf-8")
    if name not in {section for section, *_ in read_sections(text)}:
        return f"a seção {name} já não está no {shown(path)}"
    backup = backup_path(path)
    write_private(backup, text)
    write_private(path, cut_sections(text, name))
    return f"seção {name} tirada do {shown(path)}; a cópia está em {shown(backup)}"

"""Onde o roleroster guarda os seus arquivos.

Tudo fica numa pasta so (ROLEROSTER_HOME, ou a pasta de configuracao do usuario):

  .env        URL, e-mail, token e squads do Confluence (permissao 600)
  state/      sessao compartilhada entre terminais
  shell/      o script que o `role init` liga no .zshrc (ou no perfil do PowerShell)

No Windows a pasta e %APPDATA%\\roleroster.
"""
import os
import sys
from pathlib import Path


def home():
    explicit = os.environ.get("ROLEROSTER_HOME")
    if explicit:
        return Path(explicit).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "roleroster"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "roleroster"


# subprocess.run: captura a saida como texto UTF-8 (o padrao do Windows e a pagina de codigo local, que estraga os acentos)
CAPTURE_TEXT = {"capture_output": True, "encoding": "utf-8", "errors": "replace"}


def is_windows():
    return sys.platform == "win32"


def local_bin():
    """Pasta dos programas que o `role init` instala sem sudo nem administrador (Granted, AWS CLI)."""
    if is_windows():
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "roleroster" / "bin"
    return Path.home() / ".local" / "bin"


def env_file():
    return home() / ".env"


def state_dir():
    return home() / "state"


def session_file():
    return state_dir() / "session"


def shell_dir():
    return home() / "shell"


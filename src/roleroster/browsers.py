"""Navegadores do console e do login SSO, e o modo "visitante" do console.

Navegadores aceitos: Chrome, Brave, Firefox, Edge e Chromium (macOS, Linux e Windows).

Como cada conta abre no console (ROLEROSTER_CONSOLE_MODE):

  profile  um perfil fixo do navegador para todas as contas (--browser-profile do Granted)
  account  um perfil por conta, o padrao do Granted (cria um perfil novo para cada conta)
  guest    uma janela isolada a cada abertura, num diretorio de dados descartavel:
           nada entra no seletor de perfis e varias contas ficam abertas ao mesmo tempo,
           porque cada janela tem os proprios cookies (so Chrome, Brave, Edge e Chromium)

Firefox nao usa nenhum desses: o Granted abre cada conta num container (extensao Granted).
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import paths

BROWSERS = (
    ("chrome", "Google Chrome"),
    ("brave", "Brave"),
    ("firefox", "Firefox"),
    ("edge", "Microsoft Edge"),
    ("chromium", "Chromium"),
)
LABELS = dict(BROWSERS)
CHROMIUM_FAMILY = ("chrome", "brave", "edge", "chromium")
FIREFOX_ADDON_URL = "https://addons.mozilla.org/en-GB/firefox/addon/granted"

MODES = (
    ("profile", "Perfil fixo", "um perfil para todas as contas"),
    ("guest", "Visitante", "janela isolada, sem perfil"),
    ("account", "Um perfil por conta", "padrão do Granted"),
)
DEFAULT_MODE = "profile"
DEFAULT_PROFILE_NAME = "AWS"
GUEST_MAX_AGE = 2 * 24 * 3600  # diretorios de janelas visitantes mais velhos que isto sao apagados
GUEST_PREFIX = "visitante-"
GUEST_MIN_AGE = 60  # uma instancia recem-aberta ainda esta criando a janela: nao mexer
REAL_WINDOW = 200  # px nas duas dimensoes: as janelas "fantasma" do macOS tem de 24 a 166 de altura
IDLE_DIR_AGE = 300  # pasta de dados sem nenhum processo usando, parada ha mais que isto (s): e apagada

# Lista as janelas do sistema (so leitura, sem permissao): total e donos (PID) das janelas de verdade.
LIST_WINDOWS = """
ObjC.import("CoreGraphics");
const all = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo($.kCGWindowListOptionAll, $.kCGNullWindowID)));
const real = all.filter(w => w.kCGWindowLayer === 0 && Math.min(w.kCGWindowBounds.Width, w.kCGWindowBounds.Height) >= MIN_SIDE);
JSON.stringify({total: all.length, owners: real.map(w => w.kCGWindowOwnerPID)});
""".replace("MIN_SIDE", str(REAL_WINDOW))

MAC_EXECUTABLES = {
    "chrome": "Google Chrome.app/Contents/MacOS/Google Chrome",
    "brave": "Brave Browser.app/Contents/MacOS/Brave Browser",
    "firefox": "Firefox.app/Contents/MacOS/firefox",
    "edge": "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "chromium": "Chromium.app/Contents/MacOS/Chromium",
}
WINDOWS_EXECUTABLES = {  # relativo a ProgramFiles, ProgramFiles(x86) ou LOCALAPPDATA (a barra normal vale no Windows)
    "chrome": "Google/Chrome/Application/chrome.exe",
    "brave": "BraveSoftware/Brave-Browser/Application/brave.exe",
    "firefox": "Mozilla Firefox/firefox.exe",
    "edge": "Microsoft/Edge/Application/msedge.exe",
    "chromium": "Chromium/Application/chrome.exe",
}
WINDOWS_ROOTS = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
LINUX_COMMANDS = {
    "chrome": ("google-chrome", "google-chrome-stable"),
    "brave": ("brave-browser", "brave"),
    "firefox": ("firefox",),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
    "chromium": ("chromium", "chromium-browser"),
}


def find(key):
    """Caminho do executavel do navegador, ou None se nao estiver instalado."""
    if sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            candidate = base / MAC_EXECUTABLES[key]
            if candidate.exists():
                return str(candidate)
        return None
    if sys.platform.startswith("linux"):
        for command in LINUX_COMMANDS[key]:
            found = shutil.which(command)
            if found:
                return found
    if sys.platform == "win32":
        for variable in WINDOWS_ROOTS:
            root = os.environ.get(variable)
            candidate = Path(root) / WINDOWS_EXECUTABLES[key] if root else None
            if candidate and candidate.is_file():
                return str(candidate)
    return None


def installed():
    """Lista de (chave, rotulo, caminho) dos navegadores encontrados, na ordem de BROWSERS."""
    found = []
    for key, label in BROWSERS:
        path = find(key)
        if path:
            found.append((key, label, path))
    return found


def mode_label(mode):
    return next((label for key, label, _ in MODES if key == mode), mode)


# ---------------------------------------------------------------- modo visitante


def guest_dir(base=None, now=None):
    """Cria o diretorio de dados descartavel de uma janela (permissao 700)."""
    base = base or paths.home() / "browser"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = int(now if now is not None else time.time())
    for attempt in range(1000):
        candidate = base / f"{GUEST_PREFIX}{stamp}-{os.getpid()}-{attempt}"
        try:
            candidate.mkdir(mode=0o700)
            return candidate
        except FileExistsError:
            continue
    raise OSError("não consegui criar o diretório da janela")


def detached():
    """Argumentos do Popen para a janela viver sozinha, sem depender do terminal que a abriu."""
    if sys.platform == "win32":  # start_new_session e so do POSIX; 0x8 = DETACHED_PROCESS, 0x200 = CREATE_NEW_PROCESS_GROUP
        return {"creationflags": 0x00000008 | 0x00000200}
    return {"start_new_session": True}


def launch_command(browser_path, data_dir, url):
    """Comando que abre `url` numa instancia nova do navegador, com dados proprios.

    No macOS, `open -n` abre uma instancia nova e traz a janela para a frente.
    """
    flags = [f"--user-data-dir={data_dir}", "--no-first-run", "--no-default-browser-check", url]
    if sys.platform == "darwin" and ".app/Contents/MacOS/" in browser_path:
        bundle = browser_path.split("/Contents/MacOS/")[0]
        return ["open", "-n", "-a", bundle, "--args", *flags]
    return [browser_path, *flags]


def cleanup_old(base=None, max_age=GUEST_MAX_AGE, now=None):
    """Apaga as pastas de janelas visitantes que ninguem mais usa. Devolve quantas apagou.

    Uma pasta que algum processo ainda usa nunca e apagada. Sem processo, ela some depois de IDLE_DIR_AGE
    (a janela foi fechada e a instancia saiu). Se nao deu para listar os processos, vale so `max_age`.
    """
    base = base or paths.home() / "browser"
    if not base.is_dir():
        return 0
    now = now if now is not None else time.time()
    live = guest_instances(base)
    limit = max_age if live is None else IDLE_DIR_AGE
    removed = 0
    for entry in base.iterdir():
        if not (entry.name.startswith(GUEST_PREFIX) and entry.is_dir()):
            continue
        if (live and entry in live.values()) or entry.stat().st_mtime >= now - limit:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def guest_instances(base=None):
    """{pid: pasta} das instancias do navegador abertas com uma pasta visitante do roleroster (None se nao deu para listar).

    So o processo principal conta: os auxiliares (--type=renderer, gpu...) repetem a mesma pasta no comando.
    """
    base = base or paths.home() / "browser"
    marker = f"--user-data-dir={base}{os.sep}{GUEST_PREFIX}"
    try:
        done = subprocess.run(["ps", "-axo", "pid=,args="], **paths.CAPTURE_TEXT, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode:
        return None
    listing = done.stdout
    found = {}
    for line in listing.splitlines():
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit() and marker in args and " --type=" not in args:
            name = args.split(marker, 1)[1].split(" ", 1)[0]
            found[int(pid)] = base / (GUEST_PREFIX + name)
    return found


def window_owners():
    """PIDs que tem uma janela de verdade (macOS). None se nao deu para saber: nesse caso ninguem e encerrado."""
    if sys.platform != "darwin":
        return None
    try:
        done = subprocess.run(["osascript", "-l", "JavaScript", "-e", LIST_WINDOWS],
                              **paths.CAPTURE_TEXT, timeout=15, check=False)
        data = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if not data.get("total"):  # sem janela nenhuma no sistema: o servidor de janelas nao respondeu
        return None
    return set(data.get("owners", []))


def started_at(folder, default):
    """Quando a janela foi aberta, pelo nome da pasta (visitante-<epoch>-<pid>-<n>)."""
    try:
        return int(folder.name.split("-")[1])
    except (IndexError, ValueError):
        return default


def reap_idle_guests(base=None, now=None):
    """Encerra as instancias visitantes do roleroster que ficaram vivas sem janela. Devolve quantas.

    No macOS, fechar a ultima janela do Chrome nao encerra o programa: cada `role console` deixaria um
    Chrome invisivel, com o mesmo ID do Chrome do trabalho e o mesmo icone do Dock. So mexe em processo cujo
    comando leva a pasta visitante do roleroster, e so com a certeza de que nao ha janela (senao nao faz nada).
    Nao espera a saida: o navegador leva uns 5 s para fechar, e a pasta dele e apagada pela proxima limpeza.
    """
    guests = guest_instances(base)
    owners = window_owners() if guests else None
    if owners is None:
        return 0
    now = now if now is not None else time.time()
    reaped = 0
    for pid, folder in guests.items():
        if pid in owners or now - started_at(folder, now) < GUEST_MIN_AGE:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        reaped += 1
    return reaped


def open_guest(url, browser_path, base=None):
    """Abre `url` numa janela visitante. So os baseados em Chromium (Chrome, Brave, Edge e Chromium)."""
    if not url.startswith("https://"):
        raise ValueError("a URL do console precisa começar com https://")
    reap_idle_guests(base)
    cleanup_old(base)
    data_dir = guest_dir(base)
    subprocess.Popen(
        launch_command(browser_path, data_dir, url),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **detached(),
    )
    return data_dir

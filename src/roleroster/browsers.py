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

from . import __version__, paths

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
WATCH_MIN_AGE = 15  # o vigia ja pode agir numa instancia com mais que isto (s): as leituras seguidas cobrem a abertura
WATCH_INTERVAL = 5  # s entre duas conferencias do vigia
WATCH_QUIET = 3  # leituras seguidas sem janela (e sem instancia, para o vigia sair) antes de agir: 15 s
WATCH_MAX_FAILURES = 20  # leituras seguidas que falharam (ps ou janelas): o vigia desiste
WATCH_LOCK = ".vigia.lock"
WATCH_CODE = "import sys; from roleroster import browsers; sys.exit(browsers.watch(sys.argv[1]))"

# Lista as janelas visiveis do sistema (so leitura, sem permissao): total e donos (PID) das janelas de verdade.
# Nao serve a lista completa (kCGWindowListOptionAll): o macOS guarda nela uma janela fantasma, de tamanho normal e fora
# da tela, para cada janela que o Chrome fechou, e ela nao se distingue de uma minimizada ou de outro Space.
LIST_WINDOWS = """
ObjC.import("CoreGraphics");
const list = $.CGWindowListCopyWindowInfo($.kCGWindowListOptionOnScreenOnly, $.kCGNullWindowID);
const all = ObjC.deepUnwrap(ObjC.castRefToObject(list));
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


def guest_processes(base=None):
    """({pid: pasta}, {pastas com renderer}) das instancias visitantes do roleroster; None se nao deu para listar.

    So o processo principal entra no primeiro: os auxiliares (--type=renderer, gpu...) repetem a mesma pasta no comando.
    O segundo diz quais instancias ainda tem pagina aberta: o Chrome sem nenhuma janela so tem os processos gpu e utility,
    e uma janela minimizada ou em outro Space continua com os renderers dela.
    """
    base = base or paths.home() / "browser"
    marker = f"--user-data-dir={base}{os.sep}{GUEST_PREFIX}"
    try:
        done = subprocess.run(["ps", "-axo", "pid=,args="], **paths.CAPTURE_TEXT, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode:
        return None
    found, rendering = {}, set()
    for line in done.stdout.splitlines():
        pid, _, args = line.strip().partition(" ")
        if not (pid.isdigit() and marker in args):
            continue
        folder = base / (GUEST_PREFIX + args.split(marker, 1)[1].split(" ", 1)[0])
        if " --type=renderer" in args:
            rendering.add(folder)
        elif " --type=" not in args:
            found[int(pid)] = folder
    return found, rendering


def guest_instances(base=None):
    """{pid: pasta} das instancias visitantes abertas (None se nao deu para listar)."""
    processes = guest_processes(base)
    return None if processes is None else processes[0]


def window_owners():
    """PIDs que tem uma janela de verdade e visivel (macOS). None se nao deu para saber: nesse caso ninguem e encerrado."""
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


def idle_guests(guests, owners, rendering, now, min_age=GUEST_MIN_AGE):
    """PIDs das instancias visitantes sem janela, abertas ha mais que `min_age` s.

    Sem janela e: nenhuma janela visivel (`owners`) e nenhuma pagina aberta (`rendering`). Uma janela minimizada ou em
    outro Space nao esta visivel, mas tem renderer; o Chrome que perdeu a ultima janela nao tem nenhum.
    """
    return [pid for pid, folder in guests.items()
            if pid not in owners and folder not in rendering and now - started_at(folder, now) >= min_age]


def reap_idle_guests(base=None, now=None):
    """Encerra as instancias visitantes do roleroster que ficaram vivas sem janela. Devolve quantas.

    No macOS, fechar a ultima janela do Chrome nao encerra o programa: cada `role console` deixaria um
    Chrome invisivel, com o mesmo ID do Chrome do trabalho e o mesmo icone do Dock. So mexe em processo cujo
    comando leva a pasta visitante do roleroster, e so com a certeza de que nao ha janela (senao nao faz nada).
    Nao espera a saida: o navegador leva uns 5 s para fechar, e a pasta dele e apagada pela proxima limpeza.
    """
    processes = guest_processes(base)
    guests, rendering = processes or ({}, set())
    owners = window_owners() if guests else None
    if owners is None:
        return 0
    now = now if now is not None else time.time()
    reaped = 0
    for pid in idle_guests(guests, owners, rendering, now):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        reaped += 1
    return reaped


def _try_lock(base):
    """O arquivo de trava do vigia, com a trava tomada (so POSIX). None se outro vigia ja a tem."""
    import fcntl

    handle = open(base / WATCH_LOCK, "a", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def watcher_running(base):
    handle = _try_lock(base)
    if handle is None:
        return True
    handle.close()  # fechar solta a trava
    return False


def watch(base=None, interval=WATCH_INTERVAL, quiet=WATCH_QUIET, sleep=time.sleep, now=time.time):
    """O vigia: encerra cada instancia visitante assim que ela fica sem janela. Devolve o codigo de saida.

    Um so por maquina (uma trava em arquivo). Confere a cada `interval` s e so encerra uma instancia depois de
    `quiet` leituras seguidas sem janela, para uma troca de Space ou a tela bloqueada nao a derrubar. As travas sao as
    do reap_idle_guests: so processo da pasta visitante do roleroster, so com mais de WATCH_MIN_AGE, e nada acontece
    se nao deu para listar os processos ou as janelas. Sai sozinho quando nao resta nenhuma instancia visitante.
    """
    base = Path(base) if base else paths.home() / "browser"  # o processo destacado recebe a pasta como texto
    lock = _try_lock(base)
    if lock is None:
        return 0  # ja tem um vigia
    quiet_reads, closed, empty, failures = {}, set(), 0, 0
    with lock:
        lock.truncate(0)
        lock.write(f"{__version__}\n")  # quem sobe um vigia de outra versao sabe se precisa trocar este
        lock.flush()
        while True:
            processes = guest_processes(base)
            guests, rendering = (None, None) if processes is None else processes
            owners = window_owners() if guests else None
            empty = empty + 1 if guests == {} else 0
            if empty >= quiet:
                return 0  # a janela que acabou de abrir ainda pode estar subindo: por isso mais de uma leitura
            if guests is None or (guests and owners is None):
                quiet_reads = {}  # sem leitura confiavel, as anteriores nao contam como "seguidas"
                failures += 1
                if failures >= WATCH_MAX_FAILURES:
                    return 1
            elif guests:
                failures = 0
                idle = idle_guests(guests, owners, rendering, now(), WATCH_MIN_AGE)
                quiet_reads = {pid: quiet_reads.get(pid, 0) + 1 for pid in idle}
                closed &= set(guests)
                for pid, reads in quiet_reads.items():
                    if reads >= quiet and pid not in closed:
                        closed.add(pid)
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except OSError:
                            pass
            sleep(interval)


def watcher_version(base):
    """A versao do roleroster que o vigia da trava esta rodando ("" se ainda nao gravou ou e de antes da 1.5.2)."""
    try:
        return (base / WATCH_LOCK).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def watcher_pids(base):
    """PIDs dos vigias desta pasta (so o comando que o ensure_watcher monta, com a pasta no fim)."""
    try:
        done = subprocess.run(["ps", "-axo", "pid=,args="], **paths.CAPTURE_TEXT, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in done.stdout.splitlines():
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit() and WATCH_CODE in args and args.endswith(str(base)):
            found.append(int(pid))
    return found


def replace_old_watcher(base, wait=3.0, sleep=time.sleep):
    """Encerra o vigia de outra versao (um vigia antigo ficaria para sempre com o defeito dele). True se a trava ficou livre."""
    version = watcher_version(base)
    if not version:  # o vigia pode estar gravando agora: le de novo antes de achar que e de antes da 1.5.2
        sleep(0.5)
        version = watcher_version(base)
    if version == __version__:
        return False
    pids = watcher_pids(base)
    if not pids:
        return False
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(int(wait / 0.25)):
        if not watcher_running(base):
            return True
        sleep(0.25)
    return False


def ensure_watcher(base=None):
    """Sobe o vigia se nao houver um da versao atual (so no macOS: nos outros sistemas o navegador sai com a ultima janela)."""
    if sys.platform != "darwin":
        return False
    base = base or paths.home() / "browser"
    try:
        if watcher_running(base) and not replace_old_watcher(base):
            return False
        subprocess.Popen(
            [sys.executable, "-I", "-c", WATCH_CODE, str(base)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **detached(),
        )
    except OSError:
        return False
    return True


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
    ensure_watcher(base)
    return data_dir

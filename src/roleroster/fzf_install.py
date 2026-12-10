"""Oferece instalar o fzf (opcional). Nunca em silencio e nunca com `--yes` sozinho.

O fzf so melhora a busca de perfis: sem ele o roleroster usa um seletor proprio (digitar filtra, as setas
escolhem, Enter confirma). macOS com Homebrew usa `brew install fzf`. No Linux, no Windows e no macOS sem
Homebrew baixa o binario da versao fixada aqui no GitHub do fzf, confere o SHA-256 (fixado no pacote publicado no
PyPI) e copia `fzf` (ou `fzf.exe`) para ~/.local/bin (ou %LOCALAPPDATA%\\roleroster\\bin), sem sudo e sem
administrador. O roleroster acha o fzf por esse caminho, mesmo que a pasta nao esteja no PATH.

Ao subir a versao, atualize VERSION e SHA256 (os hashes saem do fzf_<versao>_checksums.txt da release).
"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

from . import paths, ui
from .granted_install import InstallError, _write_executable, bin_dir, machine, tilde

VERSION = "0.75.0"
DOCS_URL = "https://github.com/junegunn/fzf#installation"
RELEASE_URL = "https://github.com/junegunn/fzf/releases/download/v{version}/{name}"
SHA256 = {  # (sistema, arquitetura) -> SHA-256 do fzf-<VERSION>-<sistema>_<arq>.tar.gz (.zip no Windows)
    ("darwin", "arm64"): "1e76698eb481436e42119bea6aa6e2bd9552ff090789d769c286e3c3a4e0ded6",
    ("darwin", "x86_64"): "8fa67fa874468b8e73ecad2df82cc110026f45d10605128aaac6b191262d2844",
    ("linux", "arm64"): "bd0717badb6a5620387e014bb94209aac4d9eab6ab77b5348eabb0833aeb4d59",
    ("linux", "x86_64"): "0d6640f83582d991cf429754baad64b07e3a4e439a6019670f4b91da1314141c",
    ("windows", "arm64"): "56c9465827208bdfb7b8dfee56fdd6a7e5932ff0341a659350a908da885ebdca",
    ("windows", "x86_64"): "e3fb809d48094bea7f9f4df03b2fea33ae6e28a6cd32fdad9970cd79e1103901",
}
FZF_ARCH = {"x86_64": "amd64", "arm64": "arm64"}  # o nome do fzf para a arquitetura
MAX_BYTES = 20 * 1024 * 1024
MAX_BINARY = 40 * 1024 * 1024
TIMEOUT = 60


def binary_name():
    return "fzf.exe" if paths.is_windows() else "fzf"


def executable():
    """Caminho do fzf: no PATH ou na pasta onde o roleroster o instala. None se nao ha."""
    found = shutil.which("fzf")
    if found:
        return found
    local = bin_dir() / binary_name()
    return str(local) if local.is_file() and (paths.is_windows() or os.access(local, os.X_OK)) else None


def archive_name():
    system, arch = machine()
    return f"fzf-{VERSION}-{system}_{FZF_ARCH[arch]}." + ("zip" if system == "windows" else "tar.gz")


def method():
    """'brew', 'binary' ou '' quando nao ha instalacao automatica para este sistema."""
    if sys.platform == "darwin" and shutil.which("brew"):
        return "brew"
    return "binary" if machine() in SHA256 else ""


def describe(how):
    if how == "brew":
        return "brew install fzf"
    return f"baixar o fzf {VERSION} ({archive_name()}) do GitHub, conferir o SHA-256 e copiar para {tilde(bin_dir())}"


def manual_hint():
    return "brew install fzf" if method() == "brew" else f"veja {DOCS_URL}"


# ---------------------------------------------------------------- instalacao


def fetch(url):
    """Baixa o arquivo do GitHub do fzf (https) com limite de tamanho. Os testes trocam esta funcao."""
    if not url.startswith("https://github.com/junegunn/fzf/"):
        raise InstallError(f"endereço inesperado: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "roleroster"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
    except OSError as error:
        raise InstallError(f"não consegui baixar o fzf ({error})") from None
    if len(data) > MAX_BYTES:
        raise InstallError("o arquivo baixado é maior que o esperado")
    return data


def read_binary(data):
    """O conteudo do binario dentro do tar.gz (ou do zip no Windows). Recusa tudo que nao seja um arquivo comum."""
    name = binary_name()
    try:
        if machine()[0] == "windows":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = {info.filename: info for info in archive.infolist()}
                if name not in infos or infos[name].is_dir() or infos[name].file_size > MAX_BINARY:
                    raise InstallError(f"{name} não está no pacote, ou é maior que o esperado")
                return archive.read(infos[name])
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            info = tar.getmember(name)
            if not info.isfile() or info.size > MAX_BINARY:
                raise InstallError(f"{name} não é um arquivo comum dentro do pacote, ou é maior que o esperado")
            return tar.extractfile(info).read()
    except (tarfile.TarError, zipfile.BadZipFile, KeyError) as error:
        raise InstallError(f"o pacote do fzf veio num formato inesperado ({error})") from None


def install_binary(target=None):
    """Baixa, confere o SHA-256 e copia o binario para `target` (padrao: bin_dir()). Devolve a pasta."""
    data = fetch(RELEASE_URL.format(version=VERSION, name=archive_name()))
    if hashlib.sha256(data).hexdigest() != SHA256[machine()]:
        raise InstallError("o SHA-256 do arquivo baixado não confere com o esperado; nada foi instalado")
    content = read_binary(data)
    target = target or bin_dir()
    target.mkdir(parents=True, exist_ok=True)
    _write_executable(target / binary_name(), content)
    return target


def install_brew():
    done = subprocess.run(["brew", "install", "fzf"], **paths.CAPTURE_TEXT, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()[-3:]
        raise InstallError(f"`brew install fzf` falhou: {' '.join(tail)}")


def install(how=None):
    """Instala pelo caminho certo para o sistema. Devolve o texto do que fez."""
    how = how or method()
    if how == "brew":
        install_brew()
        return "fzf instalado com o Homebrew"
    if how == "binary":
        return f"fzf {VERSION} instalado em {tilde(install_binary())}"
    raise InstallError(f"não há instalação automática para este sistema; veja {DOCS_URL}")


def offer(console, choice=None):
    """Pergunta se instala o fzf. Devolve True se ele esta instalado ao final.

    choice: True instala sem perguntar (`--fzf`), False nao oferece (`--no-fzf`), None pergunta.
    Sem terminal e sem escolha explicita, so avisa: o fzf e opcional.
    """
    if executable():
        return True
    if choice is False:
        return False
    how = method()
    if not how:
        console.note(f"fzf (opcional) não instalado. Sem instalação automática aqui, veja {DOCS_URL}")
        return False
    if choice is None:
        if not console.interactive():
            console.note("fzf (opcional) não instalado. role init --fzf instala.")
            return False
        console.note("fzf (opcional): deixa a busca de perfis mais rápida. Sem ele o roleroster usa um seletor próprio.")
        console.note(f"Instalação: {describe(how)}")
        if not console.confirm("Instalar o fzf agora?"):
            console.note(f"Para instalar depois: role init --fzf ou role fix. Manual: {manual_hint()}")
            return False
    try:
        with ui.spinner("Instalando o fzf"):
            message = install(how)
    except (InstallError, OSError) as error:
        console.fail(str(error))
        console.note(f"Instalação manual: {manual_hint()}")
        return False
    console.ok(message)
    return True

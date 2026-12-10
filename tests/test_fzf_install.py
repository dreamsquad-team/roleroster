"""O instalador do fzf (opcional): o mesmo molde do Granted e da AWS CLI, e o `role fix` que o oferece."""
import hashlib
import io
import os
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from support import POSIX_ONLY
from test_granted_install import FakeConsole, make_tarball

from roleroster import cleanup, doctor, fzf_install, init, profiles
from roleroster.fixes.base import WARN, Result
from roleroster.granted_install import InstallError

LINUX = ("linux", "x86_64")
WINDOWS = ("windows", "x86_64")


class FixedMachine:
    """Fixa a arquitetura: o platform.machine() do Python 3.11 no Windows guarda '' em cache se a primeira chamada
    acontece com o ambiente zerado, como fazem outros testes da suite."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(fzf_install, "machine", return_value=LINUX)
        patch.start()
        self.addCleanup(patch.stop)


def make_zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class PlatformTest(unittest.TestCase):
    def test_macos_with_homebrew_uses_brew(self):
        with mock.patch.object(fzf_install.sys, "platform", "darwin"), \
                mock.patch.object(fzf_install.shutil, "which", return_value="/opt/homebrew/bin/brew"):
            self.assertEqual(fzf_install.method(), "brew")
            self.assertEqual(fzf_install.describe("brew"), "brew install fzf")

    def test_macos_without_homebrew_linux_and_windows_download_the_binary(self):
        for system, arch in (("darwin", "arm64"), ("linux", "x86_64"), ("linux", "arm64"), ("windows", "x86_64")):
            with mock.patch.object(fzf_install.sys, "platform", system), \
                    mock.patch.object(fzf_install.shutil, "which", return_value=None), \
                    mock.patch.object(fzf_install, "machine", return_value=(system, arch)):
                self.assertEqual(fzf_install.method(), "binary")

    def test_an_unsupported_system_has_no_automatic_install(self):
        with mock.patch.object(fzf_install.sys, "platform", "linux"), \
                mock.patch.object(fzf_install, "machine", return_value=("linux", "riscv64")):
            self.assertEqual(fzf_install.method(), "")
            self.assertIn(fzf_install.DOCS_URL, fzf_install.manual_hint())

    def test_every_platform_has_a_well_formed_pinned_hash_and_the_official_file_name(self):
        self.assertEqual(len(fzf_install.SHA256), 6)
        for (system, arch), digest in fzf_install.SHA256.items():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            with mock.patch.object(fzf_install, "machine", return_value=(system, arch)):
                ext = "zip" if system == "windows" else "tar.gz"
                self.assertRegex(fzf_install.archive_name(), rf"^fzf-{re.escape(fzf_install.VERSION)}-{system}_(amd64|arm64)\.{ext}$")

    def test_the_description_says_where_it_installs_and_that_the_hash_is_checked(self):
        with mock.patch.object(fzf_install, "machine", return_value=LINUX):
            text = fzf_install.describe("binary")
        self.assertIn("SHA-256", text)
        self.assertIn(fzf_install.VERSION, text)


class InstallBinaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "bin"

    def install(self, data, platform=LINUX, digest=None):
        digest = digest or hashlib.sha256(data).hexdigest()
        with mock.patch.object(fzf_install, "machine", return_value=platform), \
                mock.patch.object(fzf_install, "fetch", return_value=data), \
                mock.patch.dict(fzf_install.SHA256, {platform: digest}), \
                mock.patch.object(fzf_install.paths, "is_windows", return_value=platform[0] == "windows"):
            return fzf_install.install_binary(self.target)

    @POSIX_ONLY
    def test_it_installs_only_the_fzf_binary_from_the_tarball(self):
        self.install(make_tarball({"fzf": b"BINARIO", "outro": b"x"}))
        self.assertEqual((self.target / "fzf").read_bytes(), b"BINARIO")
        self.assertEqual([p.name for p in self.target.iterdir()], ["fzf"])
        self.assertTrue(os.access(self.target / "fzf", os.X_OK))

    def test_windows_takes_fzf_exe_from_the_zip(self):
        self.install(make_zip({"fzf.exe": b"EXE"}), platform=WINDOWS)
        self.assertEqual((self.target / "fzf.exe").read_bytes(), b"EXE")

    def test_a_wrong_hash_installs_nothing(self):
        with self.assertRaisesRegex(InstallError, "SHA-256"):
            self.install(make_tarball({"fzf": b"B"}), digest="0" * 64)
        self.assertFalse(self.target.exists())

    def test_a_package_without_the_binary_or_with_a_link_in_its_place_is_refused(self):
        for members in ({"outro": b"x"}, {"fzf": ("link", "/bin/sh")}):
            with self.assertRaises(InstallError):
                self.install(make_tarball(members))
        with self.assertRaises(InstallError):
            self.install(make_zip({"outro.exe": b"x"}), platform=WINDOWS)
        self.assertFalse((self.target / "fzf").exists())

    def test_garbage_instead_of_an_archive_is_refused(self):
        with self.assertRaisesRegex(InstallError, "formato inesperado"):
            self.install(b"nao e um tar")
        with self.assertRaisesRegex(InstallError, "formato inesperado"):
            self.install(b"nao e um zip", platform=WINDOWS)

    def test_a_binary_bigger_than_the_limit_is_refused(self):
        with mock.patch.object(fzf_install, "MAX_BINARY", 3), self.assertRaisesRegex(InstallError, "maior"):
            self.install(make_tarball({"fzf": b"MAIS DE TRES BYTES"}))

    @POSIX_ONLY
    def test_a_second_run_replaces_the_old_binary(self):
        self.install(make_tarball({"fzf": b"V1"}))
        self.install(make_tarball({"fzf": b"V2"}))
        self.assertEqual((self.target / "fzf").read_bytes(), b"V2")


class FetchTest(unittest.TestCase):
    def test_only_the_fzf_repository_on_github_over_https_is_downloaded(self):
        for url in ("http://github.com/junegunn/fzf/x", "https://example.com/fzf.tar.gz", "https://github.com/outro/repo/x"):
            with self.assertRaises(InstallError):
                fzf_install.fetch(url)

    def test_a_network_error_becomes_an_install_error(self):
        with mock.patch.object(fzf_install.urllib.request, "urlopen", side_effect=OSError("sem rede")), \
                self.assertRaisesRegex(InstallError, "fzf"):
            fzf_install.fetch(fzf_install.RELEASE_URL.format(version="1", name="x"))

    def test_a_download_bigger_than_the_limit_is_refused(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"x" * 11
        with mock.patch.object(fzf_install, "MAX_BYTES", 10), \
                mock.patch.object(fzf_install.urllib.request, "urlopen", return_value=response), \
                self.assertRaisesRegex(InstallError, "maior"):
            fzf_install.fetch(fzf_install.RELEASE_URL.format(version="1", name="x"))


class InstallBrewTest(unittest.TestCase):
    def test_it_runs_brew_install_fzf(self):
        with mock.patch.object(fzf_install.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            fzf_install.install_brew()
        self.assertEqual(run.call_args.args[0], ["brew", "install", "fzf"])

    def test_a_failure_shows_the_tail_of_the_output(self):
        done = mock.Mock(returncode=1, stdout="", stderr="a\nb\nc\nd\n")
        with mock.patch.object(fzf_install.subprocess, "run", return_value=done), self.assertRaisesRegex(InstallError, "b c d"):
            fzf_install.install_brew()


class ExecutableTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        patch = mock.patch.object(fzf_install, "bin_dir", lambda: self.bin)
        patch.start()
        self.addCleanup(patch.stop)

    @POSIX_ONLY
    def test_finds_the_fzf_in_the_local_folder_when_it_is_not_on_the_path(self):
        (self.bin / "fzf").write_bytes(b"x")
        (self.bin / "fzf").chmod(0o755)
        with mock.patch.object(fzf_install.shutil, "which", return_value=None):
            self.assertEqual(fzf_install.executable(), str(self.bin / "fzf"))

    def test_the_path_wins_and_nothing_found_is_none(self):
        with mock.patch.object(fzf_install.shutil, "which", return_value="/usr/bin/fzf"):
            self.assertEqual(fzf_install.executable(), "/usr/bin/fzf")
        with mock.patch.object(fzf_install.shutil, "which", return_value=None):
            self.assertIsNone(fzf_install.executable())

    @POSIX_ONLY
    def test_a_file_that_is_not_executable_does_not_count(self):
        (self.bin / "fzf").write_bytes(b"x")
        (self.bin / "fzf").chmod(0o644)
        with mock.patch.object(fzf_install.shutil, "which", return_value=None):
            self.assertIsNone(fzf_install.executable())


class OfferTest(FixedMachine, unittest.TestCase):
    def offer(self, console, choice=None, how="binary", installed=False, install=None):
        with mock.patch.object(fzf_install, "executable", return_value="/x/fzf" if installed else None), \
                mock.patch.object(fzf_install, "method", return_value=how), \
                mock.patch.object(fzf_install, "install", install or mock.Mock(return_value="fzf instalado")) as run:
            return fzf_install.offer(console, choice), run

    def test_nothing_happens_when_the_fzf_is_already_there(self):
        console = FakeConsole()
        done, run = self.offer(console, installed=True)
        self.assertTrue(done)
        run.assert_not_called()
        self.assertEqual(console.asked, [])

    def test_it_says_it_is_optional_and_what_happens_without_it_before_asking(self):
        console = FakeConsole()
        self.offer(console)
        text = " ".join(console.notes)
        self.assertIn("opcional", text)
        self.assertIn("seletor próprio", text)
        self.assertIn("SHA-256", text)
        self.assertEqual(console.asked, ["Instalar o fzf agora?"])

    def test_yes_installs(self):
        console = FakeConsole(confirm=True)
        done, run = self.offer(console)
        self.assertTrue(done)
        run.assert_called_once_with("binary")
        self.assertEqual(console.oks, ["fzf instalado"])

    def test_no_installs_nothing_and_shows_how_to_do_it_later(self):
        console = FakeConsole(confirm=False)
        done, run = self.offer(console)
        self.assertFalse(done)
        run.assert_not_called()
        self.assertTrue(any("role fix" in note and "role init --fzf" in note for note in console.notes))

    def test_without_a_terminal_it_never_installs_by_itself(self):
        console = FakeConsole(interactive=False)
        done, run = self.offer(console)
        self.assertFalse(done)
        run.assert_not_called()
        self.assertEqual(console.asked, [])
        self.assertTrue(any("role init --fzf" in note for note in console.notes))

    def test_the_explicit_flags_decide_without_asking(self):
        console = FakeConsole(interactive=False)
        done, run = self.offer(console, choice=True)
        self.assertTrue(done)
        run.assert_called_once()
        self.assertEqual(console.asked, [])
        done, run = self.offer(FakeConsole(), choice=False)
        self.assertFalse(done)
        run.assert_not_called()

    def test_a_failed_install_reports_and_points_to_the_manual_way(self):
        console = FakeConsole(confirm=True)
        done, _ = self.offer(console, install=mock.Mock(side_effect=InstallError("falhou")))
        self.assertFalse(done)
        self.assertEqual(console.fails, ["falhou"])
        self.assertTrue(any("manual" in note.lower() for note in console.notes))

    def test_an_unsupported_system_only_points_to_the_docs(self):
        console = FakeConsole()
        done, run = self.offer(console, how="")
        self.assertFalse(done)
        run.assert_not_called()
        self.assertIn(fzf_install.DOCS_URL, console.notes[0])


class InitFlagsTest(unittest.TestCase):
    def test_the_flags_are_wired(self):
        parser = init.build_parser()
        self.assertIsNone(parser.parse_args([]).fzf)
        self.assertTrue(parser.parse_args(["--fzf"]).fzf)
        self.assertFalse(parser.parse_args(["--no-fzf"]).fzf)

    def test_the_init_offers_the_fzf_between_the_granted_and_the_aws_cli(self):
        order = []
        with mock.patch.object(init.granted_install, "offer", lambda *a, **k: order.append("granted")), \
                mock.patch.object(init.fzf_install, "offer", lambda *a, **k: order.append("fzf")), \
                mock.patch.object(init.awscli_install, "offer", lambda *a, **k: order.append("aws")), \
                mock.patch.object(init, "offer_execution_policy"), \
                tempfile.TemporaryDirectory() as tmp:
            shell = "powershell" if init.paths.is_windows() else "zsh"  # o Windows so aceita o PowerShell
            rc = Path(tmp) / "rc"
            init.main(["--shell", shell, "--rc", str(rc), "--no-aws-cli", "--no-fzf", "--yes"])
        self.assertEqual(order, ["granted", "fzf", "aws"])


class DoctorTest(FixedMachine, unittest.TestCase):
    def results(self, fzf=None, how="binary", aws=None):
        with mock.patch.object(doctor.fzf_install, "executable", return_value=fzf), \
                mock.patch.object(doctor.fzf_install, "method", return_value=how), \
                mock.patch.object(doctor.awscli_install, "executable", return_value=aws), \
                mock.patch.object(doctor.awscli_install, "method", return_value=how):
            return doctor.check_optional_tools()

    def test_a_missing_fzf_is_an_optional_warning_that_asks_before_installing(self):
        fzf, _ = self.results()
        self.assertEqual(fzf.status, WARN)
        self.assertIn("opcional", fzf.text)
        self.assertTrue(fzf.ask and not fzf.destructive and fzf.fix)
        self.assertTrue(any("opcional" in line for line in fzf.plan))
        self.assertIn("role fix", fzf.hint)

    def test_the_fix_installs_with_the_method_found_here(self):
        with mock.patch.object(doctor.fzf_install, "install", return_value="feito") as install:
            fzf, _ = self.results(how="brew")
            self.assertEqual(fzf.fix(), "feito")
        install.assert_called_once_with("brew")

    def test_without_an_automatic_install_there_is_no_fix_only_the_manual_command(self):
        fzf, aws = self.results(how="")
        self.assertIsNone(fzf.fix)
        self.assertIsNone(aws.fix)
        self.assertIn("fzf", fzf.hint)

    def test_the_aws_cli_also_asks_before_installing(self):
        _, aws = self.results()
        self.assertTrue(aws.ask and aws.fix)
        self.assertTrue(any("opcional" in line for line in aws.plan))

    def test_an_installed_fzf_is_ok(self):
        fzf, _ = self.results(fzf="/usr/bin/fzf")
        self.assertEqual(fzf.status, "ok")


class FakeFixConsole(FakeConsole):
    def __init__(self, answer=True, interactive=True):
        super().__init__(interactive=interactive, confirm=answer)
        self.defaults = []

    def confirm(self, prompt, default=True):
        self.defaults.append(default)
        return super().confirm(prompt, default)

    def step(self, *a):
        pass


class AskBeforeInstallingTest(unittest.TestCase):
    def apply(self, console, **kwargs):
        result = Result(WARN, "fzf não está instalado (opcional)", fix=mock.Mock(return_value="fzf instalado"),
                        plan=["Instalação: x."], **kwargs)
        return doctor.apply_fixes(console, [("g", [result])]), result

    def test_an_optional_install_asks_with_yes_as_the_default(self):
        console = FakeFixConsole(answer=True)
        applied, result = self.apply(console, ask=True)
        self.assertEqual(applied, 1)
        self.assertEqual(console.defaults, [True])
        result.fix.assert_called_once()

    def test_a_destructive_fix_still_defaults_to_no(self):
        console = FakeFixConsole(answer=False)
        applied, result = self.apply(console, destructive=True)
        self.assertEqual((applied, console.defaults), (0, [False]))
        result.fix.assert_not_called()

    def test_no_means_nothing_is_installed(self):
        console = FakeFixConsole(answer=False)
        applied, result = self.apply(console, ask=True)
        self.assertEqual(applied, 0)
        result.fix.assert_not_called()

    def test_without_a_terminal_an_optional_install_is_skipped(self):
        console = FakeFixConsole(answer=True, interactive=False)
        applied, result = self.apply(console, ask=True)
        self.assertEqual(applied, 0)
        result.fix.assert_not_called()
        self.assertTrue(console.warns)

    def test_a_destructive_result_always_asks(self):
        self.assertTrue(Result(WARN, "x", destructive=True).ask)
        self.assertFalse(Result(WARN, "x").ask)


class PickUsesTheInstalledFzfTest(unittest.TestCase):
    def test_the_picker_runs_the_fzf_it_found_even_off_the_path(self):
        with mock.patch.object(profiles.subprocess, "run") as run:
            profiles.run_fzf(["a"], "q", True, "/home/x/.local/bin/fzf")
        self.assertEqual(run.call_args.args[0][0], "/home/x/.local/bin/fzf")
        with mock.patch.object(profiles.subprocess, "run") as run:
            profiles.run_fzf(["a"], "q", False)
        self.assertEqual(run.call_args.args[0][0], "fzf")


class UninstallActionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        patch = mock.patch.object(cleanup.granted_install, "bin_dir", lambda: self.bin)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_fzf_the_role_installed_can_be_removed_and_is_not_marked_by_default(self):
        (self.bin / fzf_install.binary_name()).write_bytes(b"x")
        action = cleanup.fzf_program_action()
        self.assertFalse(action.checked)
        self.assertIn("removido", action.run())
        self.assertFalse((self.bin / fzf_install.binary_name()).exists())

    def test_without_a_copy_in_the_local_folder_there_is_nothing_to_remove(self):
        """Um fzf do brew ou do apt nao e do roleroster: ele nao o oferece para remover."""
        self.assertIsNone(cleanup.fzf_program_action())


if __name__ == "__main__":
    unittest.main()

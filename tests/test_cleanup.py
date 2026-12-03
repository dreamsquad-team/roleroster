"""role uninstall, role clean-setup e role clean-cache: removem o que o roleroster criou, e so isso."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeKeyring  # noqa: E402
from support import POSIX_ONLY  # noqa: E402

from roleroster import awscli_install, cleanup, granted, granted_install, init, paths, synccache, vault  # noqa: E402

CONFIG = """[profile roleroster-base]
sso_role_name = RoleErrado

# ------------------ ACCOUNTS ------------------
# >>> confluence-sync (gerado pelo script, nao edite) >>>
[profile cliente]
role_arn = arn:aws:iam::111111111111:role/x
# <<< confluence-sync <<<

# ------------------ MANUAL ------------------
[profile escrito-a-mao]
region = us-east-1
"""
CREDENTIALS = "[minha-chave]\naws_access_key_id = AKIA\n\n[cliente-exported]\naws_access_key_id = ASIA\n"


class FakeConsole:
    def __init__(self, interactive=True, picks=None, confirms=()):
        self._interactive, self.picks, self.confirms = interactive, picks, list(confirms)
        self.oks, self.fails, self.notes, self.warns, self.offered = [], [], [], [], None

    def interactive(self):
        return self._interactive

    def say(self, text=""):
        pass

    def header(self, title, subtitle=""):
        pass

    def ok(self, text):
        self.oks.append(text)

    def fail(self, text):
        self.fails.append(text)

    def note(self, text):
        self.notes.append(text)

    def warn(self, text):
        self.warns.append(text)

    def confirm(self, prompt, default=True):
        return self.confirms.pop(0) if self.confirms else default

    def choose_many(self, prompt, options, checked):
        self.offered = [(label, mark) for (label, _), mark in zip(options, checked, strict=True)]
        return [index for index, mark in enumerate(checked) if mark] if self.picks is None else self.picks(options)


class CleanupCase(unittest.TestCase):
    """Uma maquina com tudo o que o roleroster cria: a pasta dele, o shell, os arquivos da AWS, o token e o Granted."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "roleroster_home"
        self.aws = Path.home() / ".aws"
        self.aws.mkdir()
        self.config = self.aws / "config_roleroster"
        self.credentials = self.aws / "credentials_roleroster"
        self.zshrc = Path.home() / ".zshrc"
        self.keyring = FakeKeyring()
        self.commands = []
        patches = (
            mock.patch.dict(os.environ, {"ROLEROSTER_HOME": str(self.home)}),
            mock.patch.object(vault, "_keyring", lambda: self.keyring),
            mock.patch.object(init, "powershell_profiles", lambda: [Path.home() / "Documents" / "PowerShell" / "profile.ps1"]),
            mock.patch.object(cleanup, "run_quiet", lambda command: self.commands.append(command)),
            mock.patch.object(cleanup, "package_command", return_value=["pipx", "uninstall", "roleroster"]),
            mock.patch.object(cleanup.os, "execvp"),
            mock.patch.object(cleanup.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            mock.patch.object(awscli_install, "executable", return_value=None),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.granted = self.install_granted_locally()
        patch = mock.patch.object(granted, "executable", lambda: str(self.granted) if self.granted.exists() else None)
        patch.start()
        self.addCleanup(patch.stop)
        self.build_machine()

    def install_granted_locally(self):
        names = granted_install.WINDOWS_FILES if paths.is_windows() else (*granted_install.FILES, "assumego")
        paths.local_bin().mkdir(parents=True, exist_ok=True)
        for name in names:
            (paths.local_bin() / name).write_text("")
        (Path.home() / ".granted").mkdir()
        (Path.home() / ".granted" / "config").write_text("DefaultBrowser = \"CHROME\"\n")
        return paths.local_bin() / ("granted.exe" if paths.is_windows() else "granted")

    def build_machine(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / ".env").write_text(f"AWS_CONFIG_FILE={self.config}\nAWS_SHARED_CREDENTIALS_FILE={self.credentials}\n")
        (self.home / "preset.toml").write_text('name = "Acme"\n')
        (self.home / "preset.source").write_text("git@github.com:acme/presets.git#acme.toml\n")
        for name in ("session", "current_profile", "recent", "sync.json", "pages.json"):
            (self.home / "state" / name).write_text("x")
        (self.home / "browser" / "visitante-1").mkdir(parents=True)
        (self.home / "shell").mkdir()
        (self.home / "shell" / "roleroster.sh").write_text("# script\n")
        block = init.render_block(self.home / "shell" / "roleroster.sh")
        self.zshrc.write_text("export EDITOR=vim\n\n" + block + "alias ll='ls -l'\n")
        self.config.write_text(CONFIG)
        self.credentials.write_text("[cliente-exported]\naws_access_key_id = ASIA\n")
        self.keyring.set_password(vault.SERVICE, vault.ACCOUNT, "tok")


class UninstallTest(CleanupCase):
    def test_the_defaults_remove_everything_the_roleroster_created_and_keep_the_programs(self):
        with mock.patch.object(cleanup.paths, "is_windows", return_value=False):  # no Windows o pacote fica para a pessoa
            self.assertEqual(cleanup.uninstall(FakeConsole(), assume_yes=True), 0)
        self.assertFalse(self.home.exists())  # .env, preset, estado, cache, janelas visitantes e o script do shell
        self.assertEqual(self.zshrc.read_text(), "export EDITOR=vim\nalias ll='ls -l'\n")  # o resto do rc fica
        self.assertFalse(self.config.exists())  # inteiro, inclusive a secao MANUAL
        self.assertFalse(self.credentials.exists())
        self.assertEqual(self.keyring.store, {})
        self.assertEqual([command[1:] for command in self.commands], list(cleanup.GRANTED_CACHES))
        self.assertTrue(self.granted.exists())  # o Granted e a AWS CLI so saem se marcados
        self.assertTrue((Path.home() / ".granted").exists())
        cleanup.os.execvp.assert_called_once_with("pipx", ["pipx", "uninstall", "roleroster"])

    def test_the_choices_offered_and_their_defaults(self):
        console = FakeConsole(confirms=[False])
        cleanup.uninstall(console)
        self.assertEqual(console.offered, [
            ("Configuração do roleroster", True), ("Token do Confluence", True), ("Integração com o shell", True),
            ("Arquivos da AWS", True), ("Logins guardados pelo Granted", True), ("Granted", False),
            ("Pacote roleroster", True),
        ])

    def test_saying_no_at_the_confirmation_removes_nothing(self):
        console = FakeConsole(confirms=[False])
        self.assertEqual(cleanup.uninstall(console), 0)
        self.assertTrue((self.home / ".env").exists())
        self.assertTrue(self.config.exists())
        self.assertEqual(self.commands, [])
        self.assertIn("Nada foi removido.", console.notes)

    def test_the_confirmation_defaults_to_no(self):
        console = FakeConsole()
        cleanup.uninstall(console)
        self.assertTrue(self.config.exists())

    def test_only_what_was_picked_is_removed(self):
        labels = ("Arquivos da AWS", "Granted")
        console = FakeConsole(picks=lambda options: [i for i, (label, _) in enumerate(options) if label in labels],
                              confirms=[True])
        cleanup.uninstall(console)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.granted.exists())
        self.assertFalse((Path.home() / ".granted").exists())  # a configuracao do Granted sai com ele
        self.assertTrue((self.home / ".env").exists())
        self.assertIn(init.BEGIN, self.zshrc.read_text())
        cleanup.os.execvp.assert_not_called()

    def test_without_a_terminal_it_needs_yes(self):
        console = FakeConsole(interactive=False)
        self.assertEqual(cleanup.uninstall(console), 1)
        self.assertTrue(self.config.exists())
        self.assertIn("--yes", console.fails[0])

    def test_a_failure_does_not_stop_the_rest_and_keeps_the_package(self):
        with mock.patch.object(cleanup, "run_quiet", side_effect=RuntimeError("keychain trancado")):
            console = FakeConsole()
            self.assertEqual(cleanup.uninstall(console, assume_yes=True), 1)
        self.assertFalse(self.config.exists())
        self.assertTrue(any("keychain trancado" in text for text in console.fails))
        cleanup.os.execvp.assert_not_called()
        self.assertTrue(any("O pacote ficou" in text for text in console.notes))

    def test_on_windows_the_package_command_is_left_for_the_person(self):
        with mock.patch.object(cleanup.paths, "is_windows", return_value=True):
            console = FakeConsole()
            cleanup.finish_package(console, ["pipx", "uninstall", "roleroster"])
        cleanup.os.execvp.assert_not_called()
        self.assertIn("Para terminar, rode: pipx uninstall roleroster", console.notes)

    def test_nothing_to_remove(self):
        for path in (self.home, self.aws):
            cleanup.remove(path)
        self.zshrc.unlink()
        self.keyring.store.clear()
        cleanup.remove(paths.local_bin())
        with mock.patch.object(cleanup, "package_command", return_value=None):
            console = FakeConsole()
            self.assertEqual(cleanup.uninstall(console), 0)
        self.assertTrue(any("remova-o pelo gerenciador que o instalou" in text for text in console.notes))
        self.assertEqual(console.notes[-1], "Nada mais a remover.")  # so o aviso do pacote, que ele nao remove sozinho
        with mock.patch.object(cleanup, "package_action", return_value=None):
            console = FakeConsole()
            cleanup.uninstall(console)
        self.assertEqual(console.notes, ["Nada do roleroster nesta máquina."])


class SharedAwsFilesTest(CleanupCase):
    """O ~/.aws/config e o ~/.aws/credentials nao sao so do roleroster: o config vai para um backup e das credenciais
    saem so as -exported."""

    def setUp(self):
        super().setUp()
        self.config, self.credentials = self.aws / "config", self.aws / "credentials"
        self.config.write_text(CONFIG)
        self.credentials.write_text(CREDENTIALS)
        (self.home / ".env").write_text(f"AWS_CONFIG_FILE={self.config}\nAWS_SHARED_CREDENTIALS_FILE={self.credentials}\n")

    def test_the_config_goes_to_a_backup_and_only_the_exported_credentials_leave(self):
        cleanup.clean_setup(FakeConsole(), assume_yes=True)
        self.assertFalse(self.config.exists())
        backups = list(self.aws.glob("config.roleroster-*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), CONFIG)
        text = self.credentials.read_text()
        self.assertIn("[minha-chave]", text)
        self.assertNotIn("exported", text)

    def test_the_plan_says_so_before_asking(self):
        console = FakeConsole(confirms=[False])
        cleanup.clean_setup(console)
        self.assertTrue(any("vai inteiro para config.roleroster-" in text for text in console.notes))
        self.assertTrue(any("saem 1 credencial exportada" in text for text in console.notes))


class ProgramsTest(CleanupCase):
    def pick_all(self):
        return FakeConsole(picks=lambda options: list(range(len(options))), confirms=[True])

    @POSIX_ONLY
    def test_a_granted_from_homebrew_is_removed_with_brew(self):
        cellar = Path(self.home.parent) / "Cellar" / "granted" / "0.40.0" / "bin"
        cellar.mkdir(parents=True)
        (cellar / "granted").write_text("")
        self.granted = Path(self.home.parent) / "brew-bin" / "granted"
        self.granted.parent.mkdir()
        self.granted.symlink_to(cellar / "granted")
        cleanup.uninstall(self.pick_all())
        self.assertIn(["brew", "uninstall", "granted"], self.commands)

    def test_a_granted_installed_some_other_way_is_only_mentioned(self):
        other = Path(self.home.parent) / "usr" / "bin" / "granted"
        other.parent.mkdir(parents=True)
        other.write_text("")
        self.granted = other
        console = FakeConsole(confirms=[False])
        cleanup.uninstall(console)
        self.assertNotIn("Granted", [label for label, _ in console.offered])
        self.assertTrue(any("veio de fora do roleroster" in text for text in console.notes))

    @POSIX_ONLY
    def test_the_aws_cli_installed_by_role_init_on_linux_leaves_with_its_links(self):
        local = awscli_install.install_dir() / "v2" / "current" / "bin"
        local.mkdir(parents=True)
        (local / "aws").write_text("")
        link = granted_install.bin_dir() / "aws"
        link.symlink_to(local / "aws")
        with mock.patch.object(awscli_install, "executable", return_value=str(link)):
            cleanup.uninstall(self.pick_all())
        self.assertFalse(awscli_install.install_dir().exists())
        self.assertFalse(link.is_symlink())

    def test_the_aws_cli_from_homebrew_or_winget_is_removed_by_them(self):
        with mock.patch.object(awscli_install, "executable", return_value="/opt/homebrew/bin/aws"), \
                mock.patch.object(cleanup, "_brew_owns", lambda path: path.endswith("aws")):
            cleanup.uninstall(self.pick_all())
        self.assertIn(["brew", "uninstall", "awscli"], self.commands)


class PackageCommandTest(unittest.TestCase):
    def test_the_package_manager_is_found_from_the_installation_folder(self):
        cases = (("/home/a/.local/share/pipx/venvs/roleroster", ["pipx", "uninstall", "roleroster"]),
                 ("/Users/a/Library/Application Support/pipx/venvs/roleroster", ["pipx", "uninstall", "roleroster"]),
                 ("C:/Users/a/pipx/venvs/roleroster", ["pipx", "uninstall", "roleroster"]),
                 ("/home/a/.local/share/uv/tools/roleroster", ["uv", "tool", "uninstall", "roleroster"]),
                 ("C:/Users/a/AppData/Roaming/uv/tools/roleroster", ["uv", "tool", "uninstall", "roleroster"]),
                 ("/home/a/.roleroster-venv", None))
        for prefix, expected in cases:
            with mock.patch.object(cleanup.sys, "prefix", prefix):
                self.assertEqual(cleanup.package_command(), expected, prefix)


class CleanSetupTest(CleanupCase):
    def test_everything_is_removed_and_the_programs_and_package_stay(self):
        console = FakeConsole(confirms=[True])
        self.assertEqual(cleanup.clean_setup(console), 0)
        self.assertFalse(self.home.exists())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.credentials.exists())
        self.assertNotIn(init.BEGIN, self.zshrc.read_text())
        self.assertEqual(self.keyring.store, {})
        self.assertEqual(len(self.commands), 2)  # os logins guardados pelo Granted
        self.assertTrue(self.granted.exists())
        cleanup.os.execvp.assert_not_called()
        self.assertIn("Para configurar de novo: role init --preset git@github.com:acme/presets.git#acme.toml e depois role sso.",
                      console.notes)

    def test_the_plan_warns_that_the_manual_section_goes_too_and_the_default_is_no(self):
        console = FakeConsole()
        self.assertEqual(cleanup.clean_setup(console), 0)
        self.assertTrue(self.config.exists())
        self.assertTrue(any("inclusive os perfis escritos à mão (seção MANUAL)" in text for text in console.notes))
        self.assertIn("Nada foi apagado.", console.notes)

    def test_without_a_terminal_it_needs_yes(self):
        self.assertEqual(cleanup.clean_setup(FakeConsole(interactive=False)), 1)
        self.assertTrue(self.config.exists())
        self.assertEqual(cleanup.clean_setup(FakeConsole(interactive=False), assume_yes=True), 0)
        self.assertFalse(self.config.exists())

    def test_without_a_preset_it_suggests_a_plain_role_init(self):
        (self.home / "preset.source").unlink()
        console = FakeConsole()
        cleanup.clean_setup(console, assume_yes=True)
        self.assertIn("Para configurar de novo: role init e depois role sso.", console.notes)

    def test_the_isolated_files_are_found_even_without_the_env(self):
        (self.home / ".env").unlink()
        cleanup.clean_setup(FakeConsole(), assume_yes=True)
        self.assertFalse(self.config.exists())


class CleanCacheTest(CleanupCase):
    def test_the_session_the_exported_credentials_the_sync_cache_and_granted_logins_are_cleared(self):
        console = FakeConsole()
        self.assertEqual(cleanup.clean_cache(console), 0)
        state = self.home / "state"
        for name in ("session", "current_profile", "sync.json", "pages.json"):
            self.assertFalse((state / name).exists(), name)
        self.assertTrue((state / "recent").exists())  # a ordem do seletor nao e cache
        self.assertNotIn("exported", self.credentials.read_text())
        self.assertEqual([command[1:] for command in self.commands], list(cleanup.GRANTED_CACHES))
        self.assertIn("Tokens SSO e credenciais em cache do Granted limpos", console.oks)

    def test_the_configuration_is_untouched(self):
        cleanup.clean_cache(FakeConsole(), assume_yes=True)
        self.assertEqual(self.config.read_text(), CONFIG)
        self.assertTrue((self.home / ".env").exists())
        self.assertIn(init.BEGIN, self.zshrc.read_text())
        self.assertEqual(self.keyring.store, {(vault.SERVICE, vault.ACCOUNT): "tok"})

    def test_saying_no_clears_nothing_and_a_script_does_not_need_to_confirm(self):
        cleanup.clean_cache(FakeConsole(confirms=[False]))
        self.assertTrue((self.home / "state" / "session").exists())
        cleanup.clean_cache(FakeConsole(interactive=False))
        self.assertFalse((self.home / "state" / "session").exists())

    def test_nothing_to_clear(self):
        self.granted.unlink()
        cleanup.clean_cache(FakeConsole(), assume_yes=True)
        console = FakeConsole()
        self.assertEqual(cleanup.clean_cache(console), 0)
        self.assertIn("Não há cache para limpar.", console.notes)
        self.assertEqual(synccache.load_state(), {})


if __name__ == "__main__":
    unittest.main()

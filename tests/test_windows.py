"""O que e do Windows, testado com simulacoes: roda em qualquer sistema (o CI do Windows roda o resto, de verdade)."""
import argparse
import hashlib
import io
import os
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from roleroster import awscli_install, browsers, cli, doctor, granted, granted_install, init, paths, profiles


def windows():
    """Faz o roleroster achar que esta no Windows (sem trocar o sistema de arquivos do teste)."""
    return mock.patch.object(paths.sys, "platform", "win32")


class FakeConsole:
    def __init__(self, interactive=True, confirm=True):
        self._interactive, self._confirm = interactive, confirm
        self.asked, self.oks, self.fails, self.notes, self.warns = [], [], [], [], []

    def interactive(self):
        return self._interactive

    def confirm(self, prompt, default=True):
        self.asked.append(prompt)
        return self._confirm

    def ok(self, text):
        self.oks.append(text)

    def fail(self, text):
        self.fails.append(text)

    def note(self, text):
        self.notes.append(text)

    def warn(self, text):
        self.warns.append(text)


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)


# ---------------------------------------------------------------- pastas


class PathsTest(TempDirTestCase):
    def test_the_programs_folder_is_under_local_app_data_on_windows(self):
        with windows(), mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp)}):
            self.assertEqual(paths.local_bin(), self.tmp / "roleroster" / "bin")

    def test_without_local_app_data_it_falls_back_to_the_user_profile(self):
        env = {key: value for key, value in os.environ.items() if key != "LOCALAPPDATA"}
        with windows(), mock.patch.dict(os.environ, env, clear=True), mock.patch.object(paths.Path, "home", return_value=self.tmp):
            os.environ.pop("LOCALAPPDATA", None)  # o conftest repoe o LOCALAPPDATA depois do clear
            self.assertEqual(paths.local_bin(), self.tmp / "AppData" / "Local" / "roleroster" / "bin")

    def test_it_is_dot_local_bin_everywhere_else(self):
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.object(paths.Path, "home", return_value=self.tmp):
            self.assertEqual(paths.local_bin(), self.tmp / ".local" / "bin")

    def test_the_roleroster_folder_is_under_app_data_on_windows(self):
        env = {key: value for key, value in os.environ.items() if key != "ROLEROSTER_HOME"}
        env["APPDATA"] = str(self.tmp)
        with windows(), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(paths.home(), self.tmp / "roleroster")


# ---------------------------------------------------------------- Granted


def make_zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


FILES = {"granted.exe": b"MZ-granted", "assumego.exe": b"MZ-assumego", "assume.ps1": b"# ps1", "assume.bat": b"@echo off",
         "assume": b"#!/bin/sh", "assume.fish": b"# fish"}


class GrantedWindowsTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.target = self.tmp / "bin"
        machine = mock.patch.object(granted_install, "machine", return_value=("windows", "x86_64"))
        machine.start()
        self.addCleanup(machine.stop)

    def serve(self, data, digest=None):
        digest = digest or hashlib.sha256(data).hexdigest()
        for patcher in (mock.patch.dict(granted_install.SHA256, {("windows", "x86_64"): digest}),
                        mock.patch.object(granted_install, "fetch", return_value=data)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_both_windows_architectures_have_a_pinned_hash(self):
        self.assertEqual({arch for system, arch in granted_install.SHA256 if system == "windows"}, {"x86_64", "arm64"})

    def test_the_windows_download_is_the_zip_and_the_method_is_binary(self):
        self.assertEqual(granted_install.archive_name(), f"granted_{granted_install.VERSION}_windows_x86_64.zip")
        with windows():
            self.assertEqual(granted_install.method(), "binary")

    def test_installs_only_the_files_roleroster_uses_and_no_link(self):
        self.serve(make_zip(FILES))
        folder = granted_install.install_binary(self.target)
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ["assume.ps1", "assumego.exe", "granted.exe"])
        self.assertEqual((self.target / "granted.exe").read_bytes(), b"MZ-granted")
        self.assertFalse((self.target / "assumego.exe").is_symlink())  # no Windows o assumego e um arquivo, nao um link

    def test_a_wrong_hash_installs_nothing(self):
        self.serve(make_zip(FILES), digest="0" * 64)
        with self.assertRaises(granted_install.InstallError):
            granted_install.install_binary(self.target)
        self.assertFalse(any(self.target.iterdir()) if self.target.exists() else False)

    def test_a_zip_without_a_needed_file_is_refused_before_writing_anything(self):
        self.serve(make_zip({name: content for name, content in FILES.items() if name != "assume.ps1"}))
        with self.assertRaises(granted_install.InstallError) as raised:
            granted_install.install_binary(self.target)
        self.assertIn("assume.ps1", str(raised.exception))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_something_that_is_not_a_zip_is_refused(self):
        self.serve(b"isto nao e um zip")
        with self.assertRaises(granted_install.InstallError):
            granted_install.install_binary(self.target)

    def test_on_windows_the_executable_is_found_in_the_programs_folder(self):
        folder = self.tmp / "roleroster" / "bin"
        folder.mkdir(parents=True)
        (folder / "granted.exe").write_bytes(b"MZ")
        (folder / "granted.exe").chmod(0o755)  # no Windows todo arquivo existente conta como executavel; aqui o teste precisa do bit
        with windows(), mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp)}), \
                mock.patch.object(granted.shutil, "which", return_value=None):
            self.assertEqual(granted.executable(), str(folder / "granted.exe"))

    def test_offering_the_install_does_not_tell_windows_users_to_edit_a_rc_file(self):
        console = FakeConsole()
        with windows(), mock.patch.object(granted, "executable", return_value=None), \
                mock.patch.object(granted_install, "install", return_value="Granted instalado"), \
                mock.patch.object(granted_install, "on_path", return_value=False):
            self.assertTrue(granted_install.offer(console, assume_yes=True))
        self.assertEqual(console.warns[-1:], ["O Granted não está instalado. O roleroster precisa dele para o login e o assume."])
        self.assertFalse(any("export PATH" in text for text in console.warns))

    def test_a_file_in_use_is_reported_instead_of_crashing(self):
        console = FakeConsole()
        with mock.patch.object(granted, "executable", return_value=None), \
                mock.patch.object(granted_install, "install", side_effect=PermissionError("em uso")):
            self.assertFalse(granted_install.offer(console, assume_yes=True))
        self.assertIn("em uso", console.fails[0])


# ---------------------------------------------------------------- AWS CLI


class AwsCliWindowsTest(TempDirTestCase):
    def test_winget_is_the_method_when_it_exists_and_nothing_otherwise(self):
        with windows(), mock.patch.object(awscli_install.shutil, "which", return_value="C:/winget.exe"):
            self.assertEqual(awscli_install.method(), "winget")
        with windows(), mock.patch.object(awscli_install.shutil, "which", return_value=None):
            self.assertEqual(awscli_install.method(), "")

    def test_the_command_is_silent_and_accepts_the_agreements(self):
        for flag in ("-e", "--id", awscli_install.WINGET_ID, "--silent", "--accept-package-agreements"):
            self.assertIn(flag, awscli_install.WINGET_COMMAND)
        self.assertIn("winget install", awscli_install.describe("winget"))

    def test_install_runs_winget_and_reports_its_failure(self):
        ok = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(awscli_install.subprocess, "run", return_value=ok) as run:
            self.assertIn("winget", awscli_install.install("winget"))
        self.assertEqual(run.call_args.args[0][:2], ["winget", "install"])
        failed = mock.Mock(returncode=1, stdout="", stderr="falhou\nsem permissão")
        with mock.patch.object(awscli_install.subprocess, "run", return_value=failed), \
                self.assertRaises(awscli_install.InstallError) as raised:
            awscli_install.install("winget")
        self.assertIn("sem permissão", str(raised.exception))

    def test_the_manual_hint_names_winget_on_windows(self):
        with windows():
            self.assertIn("winget install", awscli_install.manual_hint())

    def test_aws_is_found_in_the_default_install_folder_when_the_path_is_stale(self):
        exe = self.tmp / "Amazon" / "AWSCLIV2" / "aws.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        with windows(), mock.patch.dict(os.environ, {"ProgramFiles": str(self.tmp)}), \
                mock.patch.object(awscli_install.shutil, "which", return_value=None):
            self.assertEqual(awscli_install.executable(), str(exe))


# ---------------------------------------------------------------- navegadores


class BrowsersWindowsTest(TempDirTestCase):
    def install(self, root_variable, relative):
        exe = self.tmp / root_variable / relative
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        return exe

    def env(self):
        return {"ProgramFiles": str(self.tmp / "ProgramFiles"), "ProgramFiles(x86)": str(self.tmp / "ProgramFiles(x86)"),
                "LOCALAPPDATA": str(self.tmp / "LOCALAPPDATA")}

    def test_each_browser_is_found_in_its_usual_folder(self):
        wanted = {
            "chrome": ("ProgramFiles", "Google/Chrome/Application/chrome.exe"),
            "brave": ("ProgramFiles", "BraveSoftware/Brave-Browser/Application/brave.exe"),
            "firefox": ("ProgramFiles", "Mozilla Firefox/firefox.exe"),
            "edge": ("ProgramFiles(x86)", "Microsoft/Edge/Application/msedge.exe"),
            "chromium": ("LOCALAPPDATA", "Chromium/Application/chrome.exe"),
        }
        installed = {key: self.install(*where) for key, where in wanted.items()}
        with windows(), mock.patch.dict(os.environ, self.env(), clear=True):
            for key, exe in installed.items():
                self.assertEqual(Path(browsers.find(key)), exe, key)
            self.assertEqual([key for key, _, _ in browsers.installed()], ["chrome", "brave", "firefox", "edge", "chromium"])

    def test_chrome_installed_for_the_user_only_is_found_too(self):
        exe = self.install("LOCALAPPDATA", "Google/Chrome/Application/chrome.exe")
        with windows(), mock.patch.dict(os.environ, self.env(), clear=True):
            self.assertEqual(Path(browsers.find("chrome")), exe)

    def test_a_missing_browser_is_none_and_missing_variables_do_not_crash(self):
        with windows(), mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(browsers.find("chrome"))

    def test_the_guest_window_is_detached_with_process_creation_flags_not_a_session(self):
        with windows():
            flags = browsers.detached()
        self.assertEqual(flags, {"creationflags": 0x8 | 0x200})
        with mock.patch.object(browsers.sys, "platform", "linux"):
            self.assertEqual(browsers.detached(), {"start_new_session": True})

    def test_on_windows_open_guest_runs_the_binary_directly_and_detached(self):
        base = self.tmp / "browser"
        with windows(), mock.patch.object(browsers.subprocess, "Popen") as popen, \
                mock.patch.object(browsers, "reap_idle_guests"), mock.patch.object(browsers, "guest_instances", return_value=None):
            data_dir = browsers.open_guest("https://console.aws.amazon.com/x", "C:/Chrome/chrome.exe", base)
        self.assertEqual(popen.call_args.args[0][0], "C:/Chrome/chrome.exe")
        self.assertIn(f"--user-data-dir={data_dir}", popen.call_args.args[0])
        self.assertEqual(popen.call_args.kwargs["creationflags"], 0x8 | 0x200)
        self.assertNotIn("start_new_session", popen.call_args.kwargs)

    def test_nothing_is_closed_on_windows_because_the_browser_quits_with_its_last_window(self):
        with windows():
            self.assertIsNone(browsers.window_owners())
            self.assertEqual(browsers.reap_idle_guests(self.tmp), 0)


# ---------------------------------------------------------------- shell (init)


def args_for(*argv):
    return init.build_parser().parse_args(list(argv))


class PowerShellBlockTest(unittest.TestCase):
    def test_the_block_dot_sources_the_script_with_single_quotes(self):
        block = init.render_block(r"C:\Users\ana\AppData\Roaming\roleroster\shell\roleroster.ps1", shell="powershell")
        self.assertTrue(block.startswith(init.BEGIN) and block.rstrip().endswith(init.END))
        self.assertIn(r". 'C:\Users\ana\AppData\Roaming\roleroster\shell\roleroster.ps1'", block)
        self.assertNotIn("source", block)

    def test_an_apostrophe_in_the_user_name_is_escaped(self):
        block = init.render_block(r"C:\Users\O'Brien\roleroster.ps1", shell="powershell")
        self.assertIn(r". 'C:\Users\O''Brien\roleroster.ps1'", block)

    def test_an_explicit_home_is_set_in_the_environment_before_sourcing(self):
        block = init.render_block("/x/r.ps1", home="/h", shell="powershell")
        self.assertLess(block.index("ROLEROSTER_HOME"), block.index(". '/x"))
        self.assertIn("$env:ROLEROSTER_HOME = '/h'", block)

    def test_the_script_names_and_encodings(self):
        self.assertEqual(init.script_name("powershell"), "roleroster.ps1")
        self.assertEqual(init.script_encoding("powershell"), "utf-8-sig")
        self.assertEqual(init.script_encoding("zsh"), "utf-8")


class DetectShellTest(unittest.TestCase):
    def test_windows_is_always_powershell(self):
        with windows(), mock.patch.dict(os.environ, {"SHELL": "/usr/bin/bash"}):
            self.assertEqual(init.detect_shell(), "powershell")

    def test_pwsh_as_the_login_shell_elsewhere_is_powershell(self):
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.dict(os.environ, {"SHELL": "/usr/bin/pwsh"}):
            self.assertEqual(init.detect_shell(), "powershell")

    def test_other_shells_keep_their_names(self):
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
            self.assertEqual(init.detect_shell(), "zsh")


class PowerShellProfilesTest(TempDirTestCase):
    def run_result(self, stdout, returncode=0):
        return mock.Mock(stdout=stdout, returncode=returncode)

    def test_it_asks_each_installed_powershell_where_its_profile_is(self):
        answers = {"C:/ps5.exe": str(self.tmp / "OneDrive" / "Documentos" / "WindowsPowerShell" / "profile.ps1"),
                   "C:/pwsh.exe": str(self.tmp / "OneDrive" / "Documentos" / "PowerShell" / "profile.ps1")}
        with windows(), mock.patch.object(init, "powershell_executables", return_value=list(answers)), \
                mock.patch.object(init.subprocess, "run", side_effect=lambda cmd, **kw: self.run_result(answers[cmd[0]] + "\n")):
            profiles_found = init.powershell_profiles()
        self.assertEqual([str(p) for p in profiles_found], list(answers.values()))

    def test_it_asks_for_utf8_so_accents_in_the_user_name_survive(self):
        with windows(), mock.patch.object(init, "powershell_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init.subprocess, "run", return_value=self.run_result("C:/x/profile.ps1")) as run:
            init.powershell_profiles()
        self.assertIn("UTF8", run.call_args.args[0][-1])
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")

    def test_when_powershell_does_not_answer_it_uses_the_documented_default(self):
        with windows(), mock.patch.object(paths.Path, "home", return_value=self.tmp), \
                mock.patch.object(init, "powershell_executables", return_value=["C:/Windows/powershell.exe", "C:/pwsh.exe"]), \
                mock.patch.object(init.subprocess, "run", side_effect=OSError("sem powershell")):
            found = init.powershell_profiles()
        self.assertEqual(found, [self.tmp / "Documents" / "WindowsPowerShell" / "profile.ps1",
                                 self.tmp / "Documents" / "PowerShell" / "profile.ps1"])

    def test_two_powershells_sharing_a_profile_write_it_once(self):
        with windows(), mock.patch.object(init, "powershell_executables", return_value=["a", "b"]), \
                mock.patch.object(init.subprocess, "run", return_value=self.run_result("C:/mesmo/profile.ps1")):
            self.assertEqual(len(init.powershell_profiles()), 1)

    def test_without_any_powershell_there_is_still_one_default_path(self):
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.object(init, "powershell_executables", return_value=[]), \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp)}):
            self.assertEqual(init.powershell_profiles(), [self.tmp / "powershell" / "profile.ps1"])

    def test_windows_looks_for_both_editions_and_elsewhere_only_for_pwsh(self):
        with windows(), mock.patch.object(init.shutil, "which", side_effect=lambda name: f"C:/{name}.exe"):
            self.assertEqual([Path(p).stem for p in init.powershell_executables()], ["powershell", "pwsh"])
        with mock.patch.object(paths.sys, "platform", "linux"), \
                mock.patch.object(init.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"):
            self.assertEqual([Path(p).stem for p in init.powershell_executables()], ["pwsh"])


class PowerShellInitTest(TempDirTestCase):
    """role init de ponta a ponta no PowerShell, com perfis e pasta do roleroster temporarios."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "rr"
        self.profiles = [self.tmp / "WindowsPowerShell" / "profile.ps1", self.tmp / "PowerShell" / "profile.ps1"]
        for patcher in (
            mock.patch.dict(os.environ, {"ROLEROSTER_HOME": str(self.home)}),
            mock.patch.object(init, "powershell_profiles", return_value=self.profiles),
            mock.patch.object(init.granted_install, "offer", return_value=True),
            mock.patch.object(init.awscli_install, "offer", return_value=True),
            mock.patch.object(init, "offer_execution_policy", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_init(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = init.main(["--shell", "powershell", *argv])
        return code, out.getvalue() + err.getvalue()

    def test_it_writes_the_block_in_every_profile_with_a_bom_and_copies_the_script(self):
        code, text = self.run_init()
        self.assertEqual(code, 0)
        for profile in self.profiles:
            data = profile.read_bytes()
            self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
            self.assertIn(init.BEGIN, data.decode("utf-8-sig"))
        self.assertTrue((self.home / "shell" / "roleroster.ps1").read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertIn("Abra um terminal novo", text)

    def test_the_explicit_home_goes_to_the_profile_because_it_is_set_in_the_environment(self):
        self.run_init()
        self.assertIn("$env:ROLEROSTER_HOME", self.profiles[0].read_text(encoding="utf-8-sig"))

    def test_running_again_changes_nothing(self):
        self.run_init()
        before = [p.read_bytes() for p in self.profiles]
        code, text = self.run_init()
        self.assertEqual((code, [p.read_bytes() for p in self.profiles]), (0, before))
        self.assertIn("ja estava em dia", text)

    def test_what_was_already_in_the_profile_is_kept_even_in_ansi(self):
        self.profiles[0].parent.mkdir(parents=True)
        self.profiles[0].write_bytes("$env:NOME = 'João'\r\nSet-Alias ll ls\r\n".encode("cp1252"))
        self.run_init()
        text = self.profiles[0].read_text(encoding="utf-8-sig")
        self.assertIn("João", text)
        self.assertIn("Set-Alias ll ls", text)
        self.assertIn(init.BEGIN, text)

    def test_a_profile_that_is_already_utf8_with_a_bom_keeps_a_single_bom(self):
        self.profiles[0].parent.mkdir(parents=True)
        self.profiles[0].write_bytes(b"\xef\xbb\xbf# perfil\n")
        self.run_init()
        data = self.profiles[0].read_bytes()
        self.assertEqual(data.count(b"\xef\xbb\xbf"), 1)

    def test_uninstall_removes_the_block_everywhere_and_the_script_but_keeps_the_rest(self):
        self.profiles[1].parent.mkdir(parents=True)
        self.profiles[1].write_text("# meu perfil\n", encoding="utf-8")
        self.run_init()
        code, text = self.run_init("--uninstall")
        self.assertEqual(code, 0)
        self.assertEqual(self.profiles[1].read_text(encoding="utf-8-sig").strip(), "# meu perfil")
        self.assertNotIn(init.BEGIN, self.profiles[0].read_text(encoding="utf-8-sig"))
        self.assertFalse((self.home / "shell" / "roleroster.ps1").exists())

    def test_dry_run_prints_the_block_for_each_profile_and_writes_nothing(self):
        code, text = self.run_init("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(text.count(init.BEGIN), 2)
        self.assertFalse(any(p.exists() for p in self.profiles))

    def test_windows_refuses_the_posix_shells(self):
        out, err = io.StringIO(), io.StringIO()
        with windows(), redirect_stdout(out), redirect_stderr(err):
            code = init.main(["--shell", "zsh"])
        self.assertEqual(code, 2)
        self.assertIn("PowerShell", err.getvalue())

    def test_a_stale_script_copy_is_refreshed_after_an_upgrade(self):
        self.run_init()
        copy = self.home / "shell" / "roleroster.ps1"
        copy.write_text("# versao antiga\n", encoding="utf-8-sig")
        self.assertTrue(init.refresh_script())
        self.assertEqual(copy.read_text(encoding="utf-8-sig"), init.packaged_script("powershell"))
        self.assertTrue(copy.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertFalse(init.refresh_script())  # em dia: nada a fazer


class ExecutionPolicyTest(unittest.TestCase):
    def test_nothing_is_blocked_outside_windows(self):
        with mock.patch.object(paths.sys, "platform", "linux"):
            self.assertEqual(init.blocked_executables(), [])

    def test_only_restricted_blocks_the_profile(self):
        policies = {"C:/ps5.exe": "Restricted", "C:/pwsh.exe": "RemoteSigned"}
        with windows(), mock.patch.object(init, "powershell_executables", return_value=list(policies)), \
                mock.patch.object(init, "execution_policy", side_effect=policies.get):
            self.assertEqual(init.blocked_executables(), ["C:/ps5.exe"])
        for fine in ("RemoteSigned", "Unrestricted", "Bypass", "AllSigned", ""):
            with windows(), mock.patch.object(init, "powershell_executables", return_value=["x"]), \
                    mock.patch.object(init, "execution_policy", return_value=fine):
                self.assertEqual(init.blocked_executables(), [], fine)

    def test_the_policy_is_read_from_the_last_line_of_the_output(self):
        done = mock.Mock(stdout="aviso\nRestricted\n", returncode=0)
        with mock.patch.object(init.subprocess, "run", return_value=done):
            self.assertEqual(init.execution_policy("pwsh"), "Restricted")
        with mock.patch.object(init.subprocess, "run", side_effect=OSError):
            self.assertEqual(init.execution_policy("pwsh"), "")

    def test_the_fix_is_remote_signed_for_the_current_user_only(self):
        with mock.patch.object(init.subprocess, "run") as run, mock.patch.object(init, "execution_policy", return_value="RemoteSigned"):
            self.assertTrue(init.allow_local_scripts("C:/ps5.exe"))
        command = run.call_args.args[0][-1]
        self.assertIn("-Scope CurrentUser", command)
        self.assertIn("RemoteSigned", command)
        self.assertNotIn("LocalMachine", command)

    def test_the_fix_reports_failure_when_a_group_policy_keeps_it_restricted(self):
        with mock.patch.object(init.subprocess, "run"), mock.patch.object(init, "execution_policy", return_value="Restricted"):
            self.assertFalse(init.allow_local_scripts("C:/ps5.exe"))

    def test_it_asks_before_changing_the_policy(self):
        console = FakeConsole()
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts", return_value=True) as allow:
            self.assertTrue(init.offer_execution_policy(console))
        self.assertEqual(console.asked, ["Liberar os scripts locais para o seu usuário?"])
        allow.assert_called_once_with("C:/ps5.exe")
        self.assertIn("RemoteSigned", console.oks[0])

    def test_declining_leaves_the_policy_alone(self):
        console = FakeConsole(confirm=False)
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts") as allow:
            self.assertFalse(init.offer_execution_policy(console))
        allow.assert_not_called()

    def test_without_a_terminal_it_only_changes_it_with_yes(self):
        console = FakeConsole(interactive=False)
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts", return_value=True) as allow:
            self.assertFalse(init.offer_execution_policy(console))
            allow.assert_not_called()
            self.assertTrue(init.offer_execution_policy(console, assume_yes=True))
            allow.assert_called_once()

    def test_a_policy_set_by_the_organization_is_explained(self):
        console = FakeConsole()
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts", return_value=False):
            self.assertFalse(init.offer_execution_policy(console))
        self.assertIn("TI", console.fails[0])

    def test_nothing_is_asked_when_nothing_is_blocked(self):
        console = FakeConsole()
        with mock.patch.object(init, "blocked_executables", return_value=[]):
            self.assertTrue(init.offer_execution_policy(console))
        self.assertEqual((console.asked, console.warns), ([], []))


# ---------------------------------------------------------------- doctor


class DoctorWindowsTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.profile = self.tmp / "profile.ps1"
        self.home = self.tmp / "rr"
        for patcher in (
            mock.patch.dict(os.environ, {"ROLEROSTER_HOME": str(self.home)}),
            mock.patch.object(init, "detect_shell", return_value="powershell"),
            mock.patch.object(init, "rc_paths", return_value=[self.profile]),
            mock.patch.object(init, "blocked_executables", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def link(self):
        init.install_script("powershell")
        init.write_text(self.profile, init.apply_block("", init.render_block("x", shell="powershell")), "utf-8-sig")

    def test_not_linked_is_a_failure_with_a_fix(self):
        results = doctor.check_shell()
        self.assertEqual((results[0].status, results[0].hint), (doctor.FAIL, "role init"))
        self.assertIn("PowerShell", results[0].text)
        self.assertIsNotNone(results[0].fix)

    def test_linked_is_ok(self):
        self.link()
        results = doctor.check_shell()
        self.assertEqual([r.status for r in results], [doctor.OK])
        self.assertIn("PowerShell", results[0].text)

    def test_a_stale_script_is_a_warning(self):
        self.link()
        (self.home / "shell" / "roleroster.ps1").write_text("# velho\n", encoding="utf-8-sig")
        self.assertEqual(doctor.check_shell()[0].status, doctor.WARN)

    def test_every_profile_must_have_the_block(self):
        second = self.tmp / "outro.ps1"
        self.link()
        with mock.patch.object(init, "rc_paths", return_value=[self.profile, second]):
            self.assertEqual(doctor.check_shell()[0].status, doctor.FAIL)

    def test_a_restricted_policy_is_a_failure_that_doctor_can_fix(self):
        self.link()
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts", return_value=True) as allow:
            results = doctor.check_shell()
            self.assertEqual([r.status for r in results], [doctor.OK, doctor.FAIL])
            self.assertIn("bloqueia scripts", results[1].text)
            self.assertIn("RemoteSigned", results[1].fix())
        allow.assert_called_once_with("C:/ps5.exe")

    def test_a_policy_the_organization_controls_makes_the_fix_fail_loudly(self):
        self.link()
        with mock.patch.object(init, "blocked_executables", return_value=["C:/ps5.exe"]), \
                mock.patch.object(init, "allow_local_scripts", return_value=False):
            fix = doctor.check_shell()[1].fix
            with self.assertRaises(RuntimeError):
                fix()

    def test_the_run_init_fix_installs_the_script_of_the_current_shell(self):
        doctor._run_init("powershell")
        self.assertTrue((self.home / "shell" / "roleroster.ps1").exists())
        self.assertFalse((self.home / "shell" / "roleroster.sh").exists())

    def test_the_env_file_has_no_permission_check_on_windows(self):
        env = self.tmp / ".env"
        env.write_text("X=1\n")
        os.chmod(env, 0o666)
        with windows(), mock.patch.object(doctor.confluence, "ENV_PATH", env):
            result = doctor.check_env_file()[0]
        self.assertEqual(result.status, doctor.OK)
        self.assertNotIn("600", result.text)

    def test_assume_ps1_is_looked_for_in_the_path_and_in_the_install_folder(self):
        folder = self.tmp / "no_path"
        folder.mkdir()
        with windows(), mock.patch.dict(os.environ, {"PATH": str(self.tmp / "vazio")}), \
                mock.patch.object(granted_install, "bin_dir", return_value=folder):
            self.assertFalse(doctor.find_assume())
            (folder / "assume.ps1").write_text("")
            self.assertTrue(doctor.find_assume())
        with windows(), mock.patch.dict(os.environ, {"PATH": str(folder)}), \
                mock.patch.object(granted_install, "bin_dir", return_value=self.tmp / "nada"):
            self.assertTrue(doctor.find_assume())


# ---------------------------------------------------------------- cli e comandos


class CliWindowsTest(unittest.TestCase):
    def test_the_message_for_the_shell_commands_points_to_the_powershell_profile(self):
        err = io.StringIO()
        with windows(), redirect_stderr(err):
            self.assertEqual(cli.needs_shell("sso"), cli.EXIT_USAGE)
        text = err.getvalue()
        self.assertIn("PowerShell", text)
        self.assertNotIn("zshrc", text)
        err = io.StringIO()
        with mock.patch.object(paths.sys, "platform", "darwin"), redirect_stderr(err):
            cli.needs_shell("sso")
        self.assertIn("zshrc", err.getvalue())

    def test_granted_commands_run_as_a_child_on_windows_because_execv_does_not_replace_the_process(self):
        with windows(), mock.patch.object(cli.granted, "executable", return_value="C:/g/granted.exe"), \
                mock.patch.object(cli.subprocess, "call", return_value=3) as call, mock.patch.object(cli.os, "execv") as execv:
            self.assertEqual(cli.run_granted(["--version"]), 3)
        call.assert_called_once_with(["C:/g/granted.exe", "--version"])
        execv.assert_not_called()

    def test_granted_commands_replace_the_process_elsewhere(self):
        with mock.patch.object(paths.sys, "platform", "linux"), mock.patch.object(cli.granted, "executable", return_value="/g/granted"), \
                mock.patch.object(cli.os, "execv") as execv:
            cli.run_granted(["--version"])
        execv.assert_called_once_with("/g/granted", ["/g/granted", "--version"])

    def test_without_granted_on_windows_the_hint_is_role_init_not_brew(self):
        err = io.StringIO()
        with windows(), mock.patch.object(cli.granted, "executable", return_value=None), redirect_stderr(err):
            self.assertEqual(cli.run_granted([]), 127)
        self.assertNotIn("brew", err.getvalue())
        self.assertIn("role init", err.getvalue())

    def test_output_is_reconfigured_to_utf8_on_windows_so_the_glyphs_never_crash(self):
        stdout, stderr = mock.Mock(), mock.Mock()
        with windows(), mock.patch.object(cli.sys, "stdout", stdout), mock.patch.object(cli.sys, "stderr", stderr), \
                mock.patch.object(cli.helptext, "show"):
            cli.main([])
        for stream in (stdout, stderr):
            stream.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

    def test_a_real_cp1252_pipe_is_survived_after_the_reconfiguration(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252")
        with self.assertRaises(UnicodeEncodeError):
            stream.write("✔")
            stream.flush()
        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        stream.reconfigure(encoding="utf-8", errors="replace")
        stream.write("✔ não")
        stream.flush()
        self.assertEqual(stream.buffer.getvalue().decode("utf-8"), "✔ não")


class ProfilesWindowsTest(TempDirTestCase):
    def test_the_credentials_file_is_rewritten_on_windows_only_when_the_text_changes(self):
        """No Windows o st_mode nunca e 0o600: sem a guarda o arquivo seria regravado a cada prune."""
        path = self.tmp / "credentials"
        path.write_text("[a-exported]\naws_access_key_id = x\n", encoding="utf-8")
        args = argparse.Namespace(keep=None)
        with mock.patch.object(profiles, "credentials_path", return_value=path), \
                mock.patch.object(profiles, "prune_exported", return_value=path.read_text(encoding="utf-8")), \
                mock.patch.object(profiles, "write_private") as write, mock.patch.object(profiles.os, "name", "nt"):
            profiles.cmd_prune(args)
        write.assert_not_called()

    def test_open_console_reads_a_url_that_came_with_a_bom(self):
        browser = self.tmp / "chrome.exe"
        browser.write_bytes(b"MZ")
        stdin = io.StringIO("https://signin.example/x\n")
        with mock.patch.dict(os.environ, {"ROLEROSTER_BROWSER_PATH": str(browser)}), \
                mock.patch.object(profiles.browsers, "open_guest") as open_guest:
            self.assertEqual(profiles.cmd_open_console(argparse.Namespace(), stdin=stdin), 0)
        open_guest.assert_called_once_with("https://signin.example/x", str(browser))
        reader = io.TextIOWrapper(io.BytesIO(b"\xef\xbb\xbfhttps://signin.example/y\n"), encoding="utf-8-sig")
        self.assertEqual(reader.readline().strip(), "https://signin.example/y")


class SubprocessEncodingTest(unittest.TestCase):
    def test_captured_output_is_decoded_as_utf8_never_with_the_local_code_page(self):
        self.assertEqual(paths.CAPTURE_TEXT, {"capture_output": True, "encoding": "utf-8", "errors": "replace"})
        done = subprocess.run(["python3", "-c", "import sys; sys.stdout.buffer.write('não ✔'.encode('utf-8'))"], **paths.CAPTURE_TEXT)
        self.assertEqual(done.stdout, "não ✔")


if __name__ == "__main__":
    unittest.main()

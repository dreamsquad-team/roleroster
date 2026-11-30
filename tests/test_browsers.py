import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from roleroster import browsers


class FindTest(unittest.TestCase):
    def test_chromium_is_found_by_either_linux_command_and_on_macos(self):
        for command in ("chromium", "chromium-browser"):
            with mock.patch.object(browsers.sys, "platform", "linux"), \
                 mock.patch.object(browsers.shutil, "which", side_effect=lambda c, found=command: f"/usr/bin/{c}" if c == found else None):
                self.assertEqual(browsers.find("chromium"), f"/usr/bin/{command}")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(browsers.sys, "platform", "darwin"), \
             mock.patch.object(browsers.Path, "home", return_value=Path(tmp)):
            executable = Path(tmp) / "Applications" / browsers.MAC_EXECUTABLES["chromium"]
            executable.parent.mkdir(parents=True)
            executable.write_text("")
            self.assertTrue(browsers.find("chromium").endswith(browsers.MAC_EXECUTABLES["chromium"]))

    def test_chromium_gets_the_guest_window_like_the_other_chromium_browsers(self):
        self.assertIn("chromium", browsers.CHROMIUM_FAMILY)
        with mock.patch.object(browsers.sys, "platform", "linux"):
            command = browsers.launch_command("/usr/bin/chromium", "/d", "https://x")
        self.assertEqual(command[:2], ["/usr/bin/chromium", "--user-data-dir=/d"])

    def test_macos_finds_the_app_in_applications_or_the_user_applications(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(browsers.sys, "platform", "darwin"), \
                mock.patch.object(Path, "home", return_value=Path(tmp)):
            executable = Path(tmp) / "Applications" / browsers.MAC_EXECUTABLES["brave"]
            executable.parent.mkdir(parents=True)
            executable.write_text("")
            self.assertEqual(browsers.find("brave"), str(executable))
            self.assertIsNone(browsers.find("firefox") if not Path("/Applications/Firefox.app").exists() else None)

    def test_linux_uses_the_first_command_found_on_the_path(self):
        found = {"google-chrome-stable": "/usr/bin/google-chrome-stable"}
        with mock.patch.object(browsers.sys, "platform", "linux"), \
                mock.patch.object(browsers.shutil, "which", side_effect=lambda c: found.get(c)):
            self.assertEqual(browsers.find("chrome"), "/usr/bin/google-chrome-stable")
            self.assertIsNone(browsers.find("brave"))

    def test_windows_is_not_supported_yet(self):
        with mock.patch.object(browsers.sys, "platform", "win32"):
            self.assertIsNone(browsers.find("chrome"))

    def test_installed_keeps_the_declared_order_and_skips_missing_ones(self):
        paths = {"edge": "/e", "chrome": "/c"}
        with mock.patch.object(browsers, "find", side_effect=paths.get):
            self.assertEqual([k for k, _, _ in browsers.installed()], ["chrome", "edge"])

    def test_only_the_four_agreed_browsers(self):
        self.assertEqual([k for k, _ in browsers.BROWSERS], ["chrome", "brave", "firefox", "edge", "chromium"])


class GuestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "browser"

    def test_each_window_gets_its_own_private_directory(self):
        first = browsers.guest_dir(self.base)
        second = browsers.guest_dir(self.base)
        self.assertNotEqual(first, second)
        self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o700)

    def test_the_directory_name_never_repeats_even_in_the_same_second_and_process(self):
        names = {browsers.guest_dir(self.base, now=1000).name for _ in range(5)}
        self.assertEqual(len(names), 5)

    def test_macos_opens_a_new_instance_with_open_n(self):
        app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        with mock.patch.object(browsers.sys, "platform", "darwin"):
            command = browsers.launch_command(app, "/d", "https://x")
        self.assertEqual(command[:5], ["open", "-n", "-a", "/Applications/Google Chrome.app", "--args"])
        self.assertIn("--user-data-dir=/d", command)
        self.assertEqual(command[-1], "https://x")

    def test_other_systems_run_the_binary_directly_with_the_same_flags(self):
        with mock.patch.object(browsers.sys, "platform", "linux"):
            command = browsers.launch_command("/usr/bin/brave", "/d", "https://x")
        self.assertEqual(command[0], "/usr/bin/brave")
        for flag in ("--user-data-dir=/d", "--no-first-run", "--no-default-browser-check"):
            self.assertIn(flag, command)

    def test_cleanup_removes_only_old_visitor_directories(self):
        old, recent, other = (self.base / n for n in ("visitante-1-1-0", "visitante-2-1-0", "outra"))
        for directory in (old, recent, other):
            directory.mkdir(parents=True)
        long_ago = time.time() - browsers.GUEST_MAX_AGE - 100
        os.utime(old, (long_ago, long_ago))
        os.utime(other, (long_ago, long_ago))
        self.assertEqual(browsers.cleanup_old(self.base), 1)
        self.assertEqual((old.exists(), recent.exists(), other.exists()), (False, True, True))

    def test_cleanup_without_the_folder_does_nothing(self):
        self.assertEqual(browsers.cleanup_old(self.base), 0)

    def test_open_guest_launches_detached_and_returns_the_directory(self):
        with mock.patch.object(browsers.subprocess, "Popen") as popen, mock.patch.object(browsers.sys, "platform", "linux"), \
                mock.patch.object(browsers, "reap_idle_guests"):
            data_dir = browsers.open_guest("https://console.aws.amazon.com/x", "/usr/bin/chrome", self.base)
        command = popen.call_args.args[0]
        self.assertIn(f"--user-data-dir={data_dir}", command)
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertTrue(data_dir.is_dir())

    def test_open_guest_refuses_anything_but_https(self):
        for url in ("http://x", "file:///etc/passwd", "javascript:alert(1)", ""):
            with self.assertRaises(ValueError):
                browsers.open_guest(url, "/usr/bin/chrome", self.base)

    def test_open_guest_cleans_old_windows_first(self):
        old = self.base / "visitante-1-1-0"
        old.mkdir(parents=True)
        long_ago = time.time() - browsers.GUEST_MAX_AGE - 100
        os.utime(old, (long_ago, long_ago))
        with mock.patch.object(browsers.subprocess, "Popen"), mock.patch.object(browsers, "reap_idle_guests"), \
                mock.patch.object(browsers, "guest_instances", return_value={}):
            browsers.open_guest("https://x", "/usr/bin/chrome", self.base)
        self.assertFalse(old.exists())


class ReapTest(unittest.TestCase):
    """Fechar a ultima janela do Chrome no macOS nao o encerra: o roleroster encerra so as instancias dele, sem janela."""

    NOW = 2_000_000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "browser"
        self.base.mkdir()
        self.mac = mock.patch.object(browsers.sys, "platform", "darwin")
        self.mac.start()
        self.addCleanup(self.mac.stop)

    def folder(self, age=3600):
        folder = self.base / f"visitante-{self.NOW - age}-9-0"
        folder.mkdir()
        return folder

    def ps(self, *lines):
        return mock.Mock(stdout="\n".join(lines) + "\n", returncode=0)

    def main(self, pid, folder, extra=""):
        app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        return f"{pid} {app} --user-data-dir={folder} --no-first-run{extra}"

    def reap(self, ps_lines, owners, killed=None):
        """Roda reap_idle_guests com `ps` e a lista de janelas simulados. `killed` recebe os PIDs encerrados."""
        killed = killed if killed is not None else []
        windows = mock.Mock(stdout=json.dumps({"total": 30, "owners": owners}), returncode=0)

        def run(command, **kwargs):
            return self.ps(*ps_lines) if command[0] == "ps" else windows

        with mock.patch.object(browsers.subprocess, "run", side_effect=run), \
                mock.patch.object(browsers.os, "kill", side_effect=lambda pid, sig: killed.append((pid, sig))):
            return browsers.reap_idle_guests(self.base, now=self.NOW), killed

    def test_only_the_main_process_of_each_roleroster_guest_is_listed(self):
        folder = self.folder()
        other = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        lines = [self.main(10, folder), self.main(11, folder, " --type=renderer"), f"12 {other}",
                 f"13 {other} --user-data-dir=/Users/x/outra-pasta/visitante-1-1-0"]
        with mock.patch.object(browsers.subprocess, "run", return_value=self.ps(*lines)):
            self.assertEqual(browsers.guest_instances(self.base), {10: folder})

    def test_an_instance_without_a_window_is_asked_to_quit_without_waiting_for_it(self):
        folder = self.folder()
        count, killed = self.reap([self.main(10, folder)], owners=[999])
        self.assertEqual((count, killed), (1, [(10, browsers.signal.SIGTERM)]))
        self.assertTrue(folder.exists())  # a pasta sai na proxima limpeza, quando nenhum processo a usar

    def test_an_instance_with_a_window_is_left_alone(self):
        folder = self.folder()
        count, killed = self.reap([self.main(10, folder)], owners=[10, 999])
        self.assertEqual((count, killed), (0, []))
        self.assertTrue(folder.exists())

    def test_an_instance_that_just_opened_is_left_alone(self):
        folder = self.folder(age=5)
        count, killed = self.reap([self.main(10, folder)], owners=[])
        self.assertEqual((count, killed), (0, []))

    def test_the_users_own_browser_is_never_touched_even_without_a_window(self):
        other = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        count, killed = self.reap([f"25690 {other}"], owners=[])
        self.assertEqual((count, killed), (0, []))

    def test_each_instance_is_judged_on_its_own(self):
        a, b = self.folder(3600), self.folder(7200)
        count, killed = self.reap([self.main(10, a), self.main(20, b)], owners=[20])
        self.assertEqual([pid for pid, _ in killed], [10])
        self.assertTrue(b.exists())

    def reap_with_windows_answer(self, answer):
        """reap_idle_guests com um guest sem janela conhecida e `answer` como saida do osascript. Devolve os PIDs encerrados."""
        self.calls = getattr(self, "calls", 0) + 1
        ps = self.ps(self.main(10, self.folder(age=3600 + self.calls)))
        with mock.patch.object(browsers.subprocess, "run", side_effect=lambda c, **k: ps if c[0] == "ps" else answer), \
                mock.patch.object(browsers.os, "kill") as kill:
            browsers.reap_idle_guests(self.base, now=self.NOW)
        return [call.args[0] for call in kill.call_args_list]

    def test_when_it_cannot_tell_about_windows_nothing_is_closed(self):
        answers = (
            mock.Mock(stdout="", returncode=0),                                          # saida vazia
            mock.Mock(stdout="nao e json", returncode=0),                                # resposta ilegivel
            mock.Mock(stdout=json.dumps({"total": 0, "owners": []}), returncode=0),     # sem servidor de janelas
            mock.Mock(stdout="", returncode=1),                                          # osascript falhou
        )
        for answer in answers:
            self.assertEqual(self.reap_with_windows_answer(answer), [], answer.stdout)

    def test_outside_macos_nothing_is_closed_because_the_browser_quits_with_its_last_window(self):
        folder = self.folder()
        with mock.patch.object(browsers.sys, "platform", "linux"), \
                mock.patch.object(browsers.subprocess, "run", return_value=self.ps(self.main(10, folder))), \
                mock.patch.object(browsers.os, "kill") as kill:
            self.assertEqual(browsers.reap_idle_guests(self.base, now=self.NOW), 0)
        kill.assert_not_called()

    def test_without_guest_instances_it_does_not_even_list_the_windows(self):
        with mock.patch.object(browsers.subprocess, "run", return_value=self.ps()) as run:
            self.assertEqual(browsers.reap_idle_guests(self.base, now=self.NOW), 0)
        self.assertEqual([call.args[0][0] for call in run.call_args_list], ["ps"])

    def age(self, folder, seconds):
        stamp = time.time() - seconds
        os.utime(folder, (stamp, stamp))

    def test_cleanup_keeps_the_folder_of_a_window_that_is_still_open_however_old(self):
        folder = self.folder()
        self.age(folder, browsers.GUEST_MAX_AGE + 100)
        with mock.patch.object(browsers.subprocess, "run", return_value=self.ps(self.main(10, folder))):
            self.assertEqual(browsers.cleanup_old(self.base), 0)
        self.assertTrue(folder.exists())

    def test_cleanup_removes_a_folder_no_process_uses_after_five_minutes(self):
        gone, recent = self.folder(3600), self.folder(7200)
        self.age(gone, browsers.IDLE_DIR_AGE + 60)
        self.age(recent, browsers.IDLE_DIR_AGE - 60)
        with mock.patch.object(browsers.subprocess, "run", return_value=self.ps()):
            self.assertEqual(browsers.cleanup_old(self.base), 1)
        self.assertEqual((gone.exists(), recent.exists()), (False, True))

    def test_when_processes_cannot_be_listed_cleanup_only_removes_what_is_two_days_old(self):
        stale, old_but_maybe_open = self.folder(3600), self.folder(7200)
        self.age(stale, browsers.GUEST_MAX_AGE + 100)
        self.age(old_but_maybe_open, browsers.IDLE_DIR_AGE + 3600)
        with mock.patch.object(browsers.subprocess, "run", return_value=mock.Mock(stdout="", returncode=1)):
            self.assertIsNone(browsers.guest_instances(self.base))
            self.assertEqual(browsers.cleanup_old(self.base), 1)
        self.assertEqual((stale.exists(), old_but_maybe_open.exists()), (False, True))

    def test_when_processes_cannot_be_listed_nothing_is_closed(self):
        self.folder()
        with mock.patch.object(browsers.subprocess, "run", side_effect=OSError("sem ps")), \
                mock.patch.object(browsers.os, "kill") as kill:
            self.assertEqual(browsers.reap_idle_guests(self.base, now=self.NOW), 0)
        kill.assert_not_called()

    def test_open_guest_closes_idle_instances_before_opening_a_new_one(self):
        order = []
        with mock.patch.object(browsers, "reap_idle_guests", side_effect=lambda base: order.append("reap")), \
                mock.patch.object(browsers, "cleanup_old", side_effect=lambda base: order.append("cleanup")), \
                mock.patch.object(browsers.subprocess, "Popen", side_effect=lambda *a, **k: order.append("open")):
            browsers.open_guest("https://x", "/usr/bin/chrome", self.base)
        self.assertEqual(order, ["reap", "cleanup", "open"])


class ModesTest(unittest.TestCase):
    def test_modes_and_labels(self):
        self.assertEqual([m[0] for m in browsers.MODES], ["profile", "guest", "account"])
        self.assertEqual(browsers.mode_label("guest"), "Visitante")
        self.assertEqual(browsers.DEFAULT_MODE, "profile")


if __name__ == "__main__":
    unittest.main()

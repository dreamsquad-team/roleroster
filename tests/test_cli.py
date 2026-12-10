import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from support import POSIX_ONLY  # noqa: E402

from roleroster import cli, helptext


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


class HelpTest(unittest.TestCase):
    def test_no_arguments_and_dash_h_list_the_commands(self):
        for args in ((), ("-h",), ("--help",), ("help",)):
            code, out, _ = run(*args)
            self.assertEqual(code, 0)
            for word in ("sso", "console", "sync", "squads", "init", "granted"):
                self.assertIn(word, out)

    def test_every_documented_command_is_one_the_cli_really_handles(self):
        handled = set(cli.PROFILE_COMMANDS) | set(cli.SHELL_COMMANDS) | set(cli.FIX_ARGS) | {"init", "granted", "-h", "-v", "<outro"}
        short_options = {"-I", "-S", "-N", "-U", "-B", "-T", "-R"}
        self.assertLessEqual(helptext.command_names() - short_options, handled)

    def test_the_plain_help_is_aligned_in_two_columns(self):
        lines = [l for l in helptext.render_plain().splitlines() if l.startswith("  ")]
        columns = {l.index(l.strip().split("  ", 1)[1].strip()) for l in lines}
        self.assertEqual(len(columns), 1)

    def test_the_help_goes_to_stdout_not_stderr(self):
        _, out, err = run("-h")
        self.assertTrue(out and not err)

    def test_the_rich_help_has_a_rule_per_section_and_every_row(self):
        from rich.console import Console

        buffer = io.StringIO()
        helptext.render_rich(Console(file=buffer, width=76, highlight=False, color_system=None))
        text = buffer.getvalue()
        for title, _, rows in helptext.SECTIONS:
            self.assertIn(f"{title}", text)
            for name, _ in rows:
                self.assertIn(name, text)
        self.assertEqual(sum(l.endswith("─") for l in text.splitlines()), len(helptext.SECTIONS))

    def test_the_help_of_sso_and_console_lists_every_option_and_points_to_granted(self):
        from rich.console import Console

        for name, (_, _, sections, _footer) in helptext.COMMANDS.items():
            plain = helptext.render_command_plain(name)
            buffer = io.StringIO()
            helptext.render_command_rich(Console(file=buffer, width=76, highlight=False, color_system=None), name)
            for text in (plain, buffer.getvalue()):
                for _, _, rows in sections:
                    for option, _ in rows:
                        self.assertIn(option, text)
                self.assertIn("role assume -h", text)
        self.assertNotIn("--no-renew", helptext.render_command_plain("console"))  # so o sso renova

    def test_the_short_options_of_sso_and_console_are_all_uppercase(self):
        """As minusculas sao do assume do Granted (-r regiao, -s servico...): a ajuda nao lista nenhuma."""
        rows = helptext.SHARED_OPTIONS + helptext.SSO_OPTIONS
        shorts = [name.split(",")[0] for name, _ in rows]
        self.assertTrue(all(len(short) == 2 and short[1].isupper() for short in shorts), shorts)

    def test_internal_commands_stay_out_of_the_help(self):
        _, out, _ = run("-h")
        for word in ("session-save", "prune-exported", "pick"):
            self.assertNotIn(word, out)

    def version(self, *args, executable="/bin/granted", granted_version="0.40.0"):
        with mock.patch.object(cli.granted, "executable", return_value=executable), \
                mock.patch.object(cli.doctor, "granted_version", return_value=granted_version):
            return run(*args)

    def test_version(self):
        code, out, _ = self.version("--version")
        self.assertEqual((code, out.splitlines()), (0, [f"roleroster {cli.__version__}", "Granted 0.40.0"]))

    def test_every_spelling_of_help_and_version_is_ours_not_granted(self):
        """O Granted (Go) aceita -help e -version com um traco so: sem isto o role -help mostraria a ajuda dele."""
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            for args in (("-h",), ("--help",), ("-help",), ("help",), ("h",), ("-?",)):
                code, out, _ = run(*args)
                self.assertEqual(code, 0, args)
                self.assertIn(f"roleroster {cli.__version__}", out, args)
            for args in (("-v",), ("-V",), ("--version",), ("-version",), ("version",)):
                self.assertTrue(self.version(*args)[1].startswith(f"roleroster {cli.__version__}"), args)
        granted.assert_not_called()

    def test_the_version_says_when_granted_is_missing_or_unknown(self):
        self.assertIn("Granted não instalado (role init instala)", self.version("-v", executable=None)[1])
        self.assertIn("Granted (versão não identificada)", self.version("-v", granted_version="")[1])

    def test_sso_and_console_help_need_no_shell_and_are_ours(self):
        for args, wanted in ((("sso", "-h"), "role sso [termos]"), (("console", "--help"), "role console [termos]"),
                             (("sso", "acme", "-help"), "role sso [termos]"), (("help", "console"), "role console [termos]")):
            code, out, _ = run(*args)
            self.assertEqual(code, 0, args)
            self.assertIn(wanted, out, args)
            self.assertIn("role assume -h", out, args)

    def test_assume_help_is_the_granted_one_so_it_still_needs_the_shell(self):
        self.assertEqual(run("assume", "-h")[0], cli.EXIT_USAGE)

    def test_help_for_a_subcommand_is_in_portuguese_and_hides_the_internal_flags(self):
        for args in (("help", "sync"), ("sync", "-help"), ("sync", "--help")):
            with self.assertRaises(SystemExit) as raised:
                run(*args)
            self.assertEqual(raised.exception.code, 0)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["sync", "-h"])
        text = out.getvalue()
        self.assertIn("uso: role sync", text)
        self.assertIn("-I, --inactives", text)
        self.assertIn("mostra esta ajuda", text)
        for hidden in ("--cached", "-i,", "usage:", "show this help"):
            self.assertNotIn(hidden, text)

    def test_a_shell_folder_that_cannot_be_written_does_not_break_the_command(self):
        with mock.patch.object(cli.init, "refresh_script", side_effect=PermissionError(1, "Operation not permitted")):
            code, out, err = self.version("--version")
        self.assertEqual((code, out.splitlines()[0]), (0, f"roleroster {cli.__version__}"))
        self.assertIn("não consegui atualizar o script de shell (Operation not permitted)", err)


class DispatchTest(unittest.TestCase):
    @POSIX_ONLY
    def test_shell_commands_explain_that_they_need_the_shell(self):
        for command in ("sso", "console", "assume"):
            code, _, err = run(command)
            self.assertEqual(code, cli.EXIT_USAGE)
            self.assertIn("role init", err)
            self.assertIn("source ~/.zshrc", err)  # quem ja rodou o init so precisa de um terminal novo

    def test_profile_commands_go_to_profiles_with_the_full_arguments(self):
        with mock.patch.object(cli.profiles, "main", return_value=0) as main:
            self.assertEqual(run("sync", "-i")[0], 0)
        main.assert_called_once_with(["sync", "-i"])

    def test_init_gets_the_rest_of_the_arguments(self):
        with mock.patch.object(cli.init, "main", return_value=0) as main:
            run("init", "--aliases")
        main.assert_called_once_with(["--aliases"])

    def test_granted_prefix_is_dropped_before_calling_granted(self):
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            run("granted", "sso-tokens", "--help")
        granted.assert_called_once_with(["sso-tokens", "--help"])

    def test_unknown_commands_are_inherited_from_granted(self):
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            run("credentials", "list")
        granted.assert_called_once_with(["credentials", "list"])

    def test_a_typo_gets_a_suggestion_instead_of_the_whole_granted_help(self):
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            for typo, wanted in (("sycn", "sync"), ("stauts", "status"), ("doctr", "doctor"), ("consle", "console")):
                code, _, err = run(typo)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn(f"Você quis dizer role {wanted}?", err)
        granted.assert_not_called()

    def test_a_granted_command_or_a_word_far_from_any_command_still_goes_to_granted(self):
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            run("sso-tokens", "list")
            run("registry")
            run("xyzabc")
        self.assertEqual([c.args[0][0] for c in granted.call_args_list], ["sso-tokens", "registry", "xyzabc"])

    def test_cache_time_is_ours_and_cache_is_the_granted_one(self):
        with mock.patch.object(cli.profiles, "main", return_value=0) as main, \
                mock.patch.object(cli, "run_granted", return_value=0) as granted:
            run("cache-time", "30m")
            run("cache")
            run("cache", "clear")
        main.assert_called_once_with(["cache-time", "30m"])
        self.assertEqual([c.args[0] for c in granted.call_args_list], [["cache"], ["cache", "clear"]])

    def test_uninstall_and_the_clean_commands_are_ours_not_granted(self):
        """O Granted tem um `uninstall` (apaga a configuracao dele): o do roleroster vence; o dele e role granted uninstall."""
        with mock.patch.object(cli.profiles, "main", return_value=0) as main, \
                mock.patch.object(cli, "run_granted", return_value=0) as granted:
            for command in ("uninstall", "clean-setup", "clean-cache"):
                run(command, "--yes")
            run("granted", "uninstall")
        self.assertEqual([c.args[0] for c in main.call_args_list],
                         [["uninstall", "--yes"], ["clean-setup", "--yes"], ["clean-cache", "--yes"]])
        granted.assert_called_once_with(["uninstall"])

    def test_fix_runs_as_a_command_and_as_the_flags_dash_F_and_dash_dash_fix(self):
        with mock.patch.object(cli.profiles, "main", return_value=0) as main, \
                mock.patch.object(cli, "run_granted", return_value=0) as granted:
            for args in (("fix",), ("-F",), ("--fix",), ("-F", "--online")):
                run(*args)
        self.assertEqual([c.args[0] for c in main.call_args_list],
                         [["fix"], ["fix"], ["fix"], ["fix", "--online"]])
        granted.assert_not_called()

    def test_a_command_typed_as_a_flag_points_to_the_command(self):
        with mock.patch.object(cli, "run_granted", return_value=0) as granted:
            for flag in ("--clean-setup", "--clean-cache", "--uninstall"):
                code, _, err = run(flag)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn(f"sem os traços: role {flag[2:]}", err)
        granted.assert_not_called()

    def test_role_cache_with_a_duration_from_version_1_3_still_works(self):
        with mock.patch.object(cli.profiles, "main", return_value=0) as main:
            run("cache", "1h")
        main.assert_called_once_with(["cache-time", "1h"])


class RunGrantedTest(unittest.TestCase):
    @POSIX_ONLY
    def test_executes_the_binary_with_the_arguments(self):
        with mock.patch.object(cli.granted, "executable", return_value="/bin/granted"), \
                mock.patch.object(cli.os, "execv") as execv:
            cli.run_granted(["doctor"])
        execv.assert_called_once_with("/bin/granted", ["/bin/granted", "doctor"])

    @POSIX_ONLY
    def test_explains_how_to_install_when_it_is_missing(self):
        with mock.patch.object(cli.granted, "executable", return_value=None):
            err = io.StringIO()
            with redirect_stderr(err):
                code = cli.run_granted(["doctor"])
        self.assertEqual(code, 127)
        self.assertIn("role init", err.getvalue())
        self.assertIn("brew install", err.getvalue())


if __name__ == "__main__":
    unittest.main()

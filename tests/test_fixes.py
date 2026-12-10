"""role fix: os consertos da pasta fixes/, e a pergunta antes de apagar algo."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from support import POSIX_ONLY, assert_mode

from roleroster import doctor, profiles
from roleroster.fixes import credentials
from roleroster.fixes.base import OK, WARN, Result

CONFIG = """[sso-session dreamsquad-login]
sso_region = us-east-1

[profile DREAMSQUAD]
sso_session = dreamsquad-login

[profile jusfy]
source_profile = DREAMSQUAD
role_arn = arn:aws:iam::111111111111:role/login
"""
CREDENTIALS = """# chaves antigas
[jusfy]
role_arn = arn:aws:iam::111111111111:role/login
source_profile = dreamsquad
region = us-east-1

[vibz]
aws_access_key_id = AKIAEXAMPLEKEYONE
aws_secret_access_key = secret-one

[starbro]
aws_access_key_id = AKIAEXAMPLEKEYTWO
aws_secret_access_key = secret-two
"""


class CredentialsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "config_roleroster"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.credentials = self.root / "credentials"
        self.credentials.write_text(CREDENTIALS, encoding="utf-8")
        for patch in (mock.patch.dict(os.environ, {"AWS_CONFIG_FILE": str(self.config)}),
                      mock.patch.object(credentials, "default_file", lambda: self.credentials)):
            patch.start()
            self.addCleanup(patch.stop)

    def backups(self):
        return sorted(self.root.glob("credentials.bak-*"))


class ShadowTest(CredentialsCase):
    def test_a_section_that_redefines_a_config_profile_with_a_role_is_found(self):
        self.assertEqual(credentials.shadows(), ["jusfy"])

    def test_a_section_with_only_access_keys_is_not_a_shadow(self):
        """O teste com o Granted 0.40.0: chaves estaticas no credentials nao atrapalharam o login."""
        self.credentials.write_text("[jusfy]\naws_access_key_id = A\naws_secret_access_key = B\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), [])

    def test_a_section_that_is_not_a_config_profile_is_left_alone(self):
        self.credentials.write_text("[outro]\nrole_arn = arn:aws:iam::1:role/x\nsource_profile = y\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), [])

    def test_the_names_are_compared_exactly(self):
        """O Granted diferencia maiusculas de minusculas: Jusfy nao e jusfy."""
        self.credentials.write_text("[Jusfy]\nrole_arn = arn:aws:iam::1:role/x\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), [])

    def test_credential_process_and_sso_session_also_redefine_a_profile(self):
        self.credentials.write_text("[jusfy]\ncredential_process = x\n[DREAMSQUAD]\nsso_session = s\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), ["jusfy", "DREAMSQUAD"])

    def test_the_default_profile_counts(self):
        self.config.write_text(CONFIG + "\n[default]\nregion = us-east-1\n", encoding="utf-8")
        self.credentials.write_text("[default]\nrole_arn = arn:aws:iam::1:role/x\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), ["default"])

    def test_a_commented_key_does_not_count(self):
        self.credentials.write_text("[jusfy]\n# role_arn = x\naws_access_key_id = A\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(), [])

    def test_nothing_to_compare_is_none(self):
        self.credentials.unlink()
        self.assertIsNone(credentials.shadows())
        self.credentials.write_text(CREDENTIALS, encoding="utf-8")
        self.config.unlink()
        self.assertIsNone(credentials.shadows())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(credentials.shadows())

    def test_the_config_can_come_as_an_argument(self):
        other = self.root / "other"
        other.write_text("[profile vibz]\nsource_profile = x\nrole_arn = y\n", encoding="utf-8")
        self.credentials.write_text("[vibz]\nrole_arn = z\n", encoding="utf-8")
        self.assertEqual(credentials.shadows(other), ["vibz"])


class CheckTest(CredentialsCase):
    def test_a_shadow_is_a_destructive_fixable_warning_with_a_plan(self):
        [result] = credentials.check()
        self.assertEqual(result.status, WARN)
        self.assertTrue(result.destructive and result.fix)
        self.assertIn("jusfy", result.text)
        self.assertTrue(any("[jusfy]" in line for line in result.plan))
        self.assertTrue(any("cópia" in line for line in result.plan))

    def test_each_shadowed_profile_is_its_own_result_so_each_one_asks(self):
        self.credentials.write_text("[jusfy]\nrole_arn = a\n[DREAMSQUAD]\nsso_session = s\n", encoding="utf-8")
        self.assertEqual(len(credentials.check()), 2)

    def test_no_shadow_is_an_ok_line_and_no_credentials_is_silent(self):
        self.credentials.write_text("[vibz]\naws_access_key_id = A\n", encoding="utf-8")
        self.assertEqual([r.status for r in credentials.check()], [OK])
        self.credentials.unlink()
        self.assertEqual(credentials.check(), [])

    def test_an_unreadable_file_is_not_a_failure_of_the_check(self):
        with mock.patch.object(credentials, "shadows", side_effect=PermissionError):
            self.assertEqual(credentials.check(), [])


class RemoveTest(CredentialsCase):
    def test_it_keeps_a_copy_and_takes_only_that_section_out(self):
        message = credentials.remove_section("jusfy")
        text = self.credentials.read_text(encoding="utf-8")
        self.assertNotIn("[jusfy]", text)
        self.assertNotIn("role_arn", text)
        for kept in ("# chaves antigas", "[vibz]", "AKIAEXAMPLEKEYONE", "[starbro]", "secret-two"):
            self.assertIn(kept, text)
        [backup] = self.backups()
        self.assertEqual(backup.read_text(encoding="utf-8"), CREDENTIALS)
        self.assertIn("jusfy", message)

    @POSIX_ONLY
    def test_the_copy_and_the_file_are_private(self):
        self.credentials.chmod(0o644)
        credentials.remove_section("jusfy")
        assert_mode(self, self.credentials, 0o600)
        assert_mode(self, self.backups()[0], 0o600)

    def test_it_never_prints_a_value_from_the_file(self):
        message = credentials.remove_section("jusfy")
        for secret in ("arn:aws:iam", "dreamsquad", "AKIA", "secret-"):
            self.assertNotIn(secret, message)

    def test_a_section_that_is_gone_changes_nothing_and_makes_no_copy(self):
        credentials.remove_section("jusfy")
        before = self.credentials.read_text(encoding="utf-8")
        self.assertIn("já não está", credentials.remove_section("jusfy"))
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), before)
        self.assertEqual(len(self.backups()), 1)

    def test_two_runs_in_the_same_second_keep_both_copies(self):
        self.credentials.write_text(CREDENTIALS + "\n[vibz-role]\nrole_arn = x\n", encoding="utf-8")
        self.config.write_text(CONFIG + "\n[profile vibz-role]\nsource_profile = a\nrole_arn = b\n", encoding="utf-8")
        credentials.remove_section("jusfy")
        credentials.remove_section("vibz-role")
        self.assertEqual(len(self.backups()), 2)

    def test_a_duplicated_section_goes_out_whole(self):
        self.credentials.write_text("[jusfy]\nrole_arn = a\n\n[vibz]\nx = 1\n\n[jusfy]\nrole_arn = b\n", encoding="utf-8")
        credentials.remove_section("jusfy")
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), "[vibz]\nx = 1\n\n")

    def test_after_the_fix_the_check_is_ok(self):
        credentials.remove_section("jusfy")
        self.assertEqual([r.status for r in credentials.check()], [OK])


class FakeConsole:
    def __init__(self, answer=True, interactive=True):
        self.answer, self._interactive, self.lines, self.asked = answer, interactive, [], []

    def interactive(self):
        return self._interactive

    def confirm(self, prompt, default=True):
        self.asked.append((prompt, default))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    def of(self, kind):
        return [text for k, text in self.lines if k == kind]

    def ok(self, text):
        self.lines.append(("ok", text))

    def warn(self, text):
        self.lines.append(("warn", text))

    def fail(self, text):
        self.lines.append(("fail", text))

    def note(self, text):
        self.lines.append(("note", text))

    def step(self, index, total, title):
        self.lines.append(("step", title))


class ApplyDestructiveTest(CredentialsCase):
    def apply(self, console):
        return doctor.apply_fixes(console, [("g", credentials.check())])

    def test_yes_applies_the_fix_after_showing_the_plan(self):
        console = FakeConsole(answer=True)
        self.assertEqual(self.apply(console), 1)
        self.assertNotIn("[jusfy]", self.credentials.read_text(encoding="utf-8"))
        self.assertTrue(any("[jusfy]" in line for line in console.of("note")))
        self.assertTrue(console.of("ok"))

    def test_the_question_defaults_to_no(self):
        console = FakeConsole(answer=False)
        self.apply(console)
        self.assertEqual(console.asked[0][1], False)

    def test_no_leaves_the_file_exactly_as_it_was(self):
        console = FakeConsole(answer=False)
        self.assertEqual(self.apply(console), 0)
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), CREDENTIALS)
        self.assertEqual(self.backups(), [])
        self.assertTrue(any("Não mexi" in text for text in console.of("note")))

    def test_without_a_terminal_it_does_not_ask_and_does_not_touch_the_file(self):
        console = FakeConsole(answer=True, interactive=False)
        self.assertEqual(self.apply(console), 0)
        self.assertEqual(console.asked, [])
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), CREDENTIALS)
        self.assertTrue(console.of("warn"))

    def test_a_closed_input_counts_as_no(self):
        console = FakeConsole(answer=EOFError())
        self.assertEqual(self.apply(console), 0)
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), CREDENTIALS)

    def test_ctrl_c_cancels_the_whole_command(self):
        with self.assertRaises(KeyboardInterrupt):
            self.apply(FakeConsole(answer=KeyboardInterrupt()))
        self.assertEqual(self.credentials.read_text(encoding="utf-8"), CREDENTIALS)

    def test_a_safe_fix_never_asks(self):
        console = FakeConsole(answer=False)
        result = Result(WARN, "algo", fix=lambda: "feito")
        self.assertEqual(doctor.apply_fixes(console, [("g", [result])]), 1)
        self.assertEqual(console.asked, [])


class WiringTest(CredentialsCase):
    def test_the_doctor_runs_the_fixes_in_the_configuration_group(self):
        others = [name for name in dir(doctor) if name.startswith("check_")]
        patches = [mock.patch.object(doctor, name, lambda *a, **k: []) for name in others]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        groups = dict(doctor.collect())
        self.assertTrue(any("jusfy" in r.text for r in groups["Configuração"]))

    def test_the_fix_command_runs_the_doctor_with_fix_on(self):
        with mock.patch.object(profiles.doctor, "run", return_value=0) as run:
            args = profiles.build_parser().parse_args(["fix", "--online"])
            args.run(args)
        self.assertEqual(run.call_args.kwargs, {"fix": True, "online": True})

    def test_the_sync_points_to_role_fix_when_the_credentials_hide_a_profile(self):
        err = io.StringIO()
        with redirect_stderr(err):
            profiles.warn_hidden_by_credentials(self.config)
        self.assertIn("jusfy", err.getvalue())
        self.assertIn("role fix", err.getvalue())

    def test_the_sync_stays_quiet_when_nothing_is_hidden(self):
        self.credentials.write_text("[vibz]\naws_access_key_id = A\n", encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            profiles.warn_hidden_by_credentials(self.config)
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

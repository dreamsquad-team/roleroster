"""Testes do roleroster.ps1: carrega o arquivo de verdade no PowerShell (o 7, `pwsh`, e no Windows tambem o 5.1,
`powershell`), com ROLEROSTER_HOME isolado e um `assume.ps1` de mentira que registra os argumentos recebidos.
As mesmas classes rodam nos dois; pulam sozinhas se o PowerShell nao existir."""
import datetime
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
from pathlib import Path

from roleroster import __version__, init

SCRIPT = Path(__file__).resolve().parent.parent / "src" / "roleroster" / "shell" / "roleroster.ps1"
SCRIPTS_DIR = sysconfig.get_path("scripts")  # onde o pip instala o comando roleroster (venv ou nao)
WINDOWS = sys.platform == "win32"
STUB = """Add-Content -LiteralPath $env:STUB_LOG -Value ("assume " + ($args -join ' '))
if ($env:STUB_FAIL) { exit 1 }
if ($args -contains '-u') {
    $url = if ($env:STUB_URL) { $env:STUB_URL } else { 'https://signin.example/console?token=abc' }
    Write-Host $url
    exit 0
}
$env:AWS_PROFILE = $args[0]
$env:AWS_CREDENTIAL_EXPIRATION = $env:STUB_EXPIRATION
exit 0
"""
PURGED = ("AWS_", "ROLEROSTER_", "GRANTED_", "CONFLUENCE_", "STUB_")


def iso(seconds_from_now):
    moment = datetime.datetime.fromtimestamp(time.time() + seconds_from_now, datetime.timezone.utc)
    return moment.isoformat()


class PowerShellTestCase(unittest.TestCase):
    SHELL_NAME = "pwsh"  # a subclasse Windows PowerShell 5.1 roda os mesmos testes em `powershell`

    @classmethod
    def setUpClass(cls):
        if not shutil.which(cls.SHELL_NAME):
            raise unittest.SkipTest(f"{cls.SHELL_NAME} nao instalado")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.home = root / "roleroster_home"
        self.home.mkdir()
        self.state = self.home / "state"
        self.state.mkdir()
        self.stub = root / "assume.ps1"
        self.stub.write_text(STUB, encoding="utf-8-sig")
        self.log = root / "stub.log"
        self.config = root / "config"
        self.config.write_text("[profile perfil]\nregion = us-east-1\n")
        self.script = root / "roleroster.ps1"
        self.script.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8-sig")  # o BOM que o role init grava
        base = {key: value for key, value in os.environ.items() if not key.startswith(PURGED)}
        self.env = {
            **base,
            "PATH": SCRIPTS_DIR + os.pathsep + base.get("PATH", ""),
            "ROLEROSTER_HOME": str(self.home),
            "AWS_CONFIG_FILE": str(self.config),
            "AWS_SHARED_CREDENTIALS_FILE": str(root / "credentials"),
            "STUB_LOG": str(self.log),
            "STUB_EXPIRATION": iso(3600),
        }

    def run_powershell(self, body, env, load_script=True):
        """Roda `body` num PowerShell novo, a partir de um .ps1 (evita o inferno de aspas do -Command)."""
        lines = ["$utf8 = New-Object System.Text.UTF8Encoding($false)",  # sem BOM, como o PowerShell de verdade
                 "[Console]::OutputEncoding = $utf8", "$OutputEncoding = $utf8"]
        if load_script:
            lines.append(f". '{self.script}'")
        lines.append(body)
        runner = self.root / f"run-{time.monotonic_ns()}.ps1"
        runner.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        argv = [shutil.which(self.SHELL_NAME), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(runner)]
        return subprocess.run(argv, env=env, capture_output=True, encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)

    def ps(self, body, **extra_env):
        """Devolve (stdout, stderr). O Write-Host do PowerShell cai no stdout; as mensagens do roleroster, no stderr."""
        done = self.run_powershell(f"$global:_AwsAssume = '{self.stub}'\n{body}", {**self.env, **extra_env})
        return done.stdout, done.stderr

    def messages(self, body, **extra_env):
        out, err = self.ps(body, **extra_env)
        return out + err

    def write_session(self, expires_in, renew_until_in=3 * 3600, renew="1", profile="g4"):
        now = int(time.time())
        (self.state / "session").write_text(
            f"profile={profile}\nexpires={now + expires_in}\nrenew_until={now + renew_until_in}\nrenew={renew}\n"
        )

    def session(self):
        return dict(line.split("=", 1) for line in (self.state / "session").read_text().splitlines())

    def assume_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []


class AutoRenewTest(PowerShellTestCase):
    def test_renews_when_less_than_10_minutes_remain_and_keeps_the_window(self):
        self.write_session(expires_in=300)
        window = self.session()["renew_until"]
        text = self.messages("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), ["assume g4"])
        self.assertNotIn("Renovando", text)  # o aviso de andamento vem desligado
        session = self.session()
        self.assertEqual(session["renew_until"], window)  # a janela de 12 h nao se estende sozinha
        self.assertGreater(int(session["expires"]), time.time() + 3000)
        self.assertEqual((self.state / "current_profile").read_text().strip(), "g4-exported")
        self.assertFalse((self.state / "renew.lock").exists())

    def test_does_nothing_while_there_is_time(self):
        self.write_session(expires_in=3000)
        self.ps("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), [])

    def test_does_nothing_without_a_session_or_with_renewal_turned_off(self):
        self.ps("_AwsAutoRenew")
        self.write_session(expires_in=60, renew="0")
        self.ps("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), [])

    def test_stops_when_the_12_hour_window_is_over_and_says_so_once(self):
        (self.home / ".env").write_text("ROLEROSTER_RENEW_NOTICES=1\n")  # o aviso so aparece com role notices on
        self.write_session(expires_in=60, renew_until_in=-10)
        text = self.messages("_AwsAutoRenew; _AwsAutoRenew")
        self.assertEqual(self.assume_calls(), [])
        self.assertEqual(text.count("terminou"), 1)  # avisa uma vez, nao a cada prompt

    def test_a_fresh_lock_means_another_terminal_is_renewing(self):
        self.write_session(expires_in=60)
        (self.state / "renew.lock").write_text("")
        self.ps("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), [])
        self.assertTrue((self.state / "renew.lock").exists())

    def test_a_stale_lock_from_a_dead_terminal_is_cleaned_and_the_next_prompt_renews(self):
        self.write_session(expires_in=60)
        lock = self.state / "renew.lock"
        lock.write_text("")
        old = time.time() - 400
        os.utime(lock, (old, old))
        self.ps("_AwsAutoRenew")
        self.assertFalse(lock.exists())
        self.assertEqual(self.assume_calls(), [])
        self.ps("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), ["assume g4"])

    def test_failure_backs_off_instead_of_retrying_at_every_prompt(self):
        self.write_session(expires_in=60)
        text = self.messages("_AwsAutoRenew; _AwsAutoRenew; _AwsAutoRenew", STUB_FAIL="1")
        self.assertEqual(self.assume_calls(), ["assume g4"])
        self.assertIn("Não consegui renovar", text)
        self.assertFalse((self.state / "renew.lock").exists())

    def test_a_failed_assume_never_counts_as_renewed_even_with_a_stale_profile_in_the_terminal(self):
        self.write_session(expires_in=60)
        out, _ = self.ps('$env:AWS_PROFILE = "antigo"; _AwsAutoRenew; Write-Output "P=$env:AWS_PROFILE"', STUB_FAIL="1")
        self.assertFalse((self.state / "current_profile").exists())
        self.assertNotIn("g4-exported", out)


class SsoFlagsTest(PowerShellTestCase):
    def test_sso_shares_the_session_and_renews_by_default(self):
        out, err = self.ps('role sso perfil; Write-Output "PROFILE=$env:AWS_PROFILE"')
        self.assertIn("PROFILE=perfil-exported", out)
        self.assertEqual(self.assume_calls(), ["assume perfil"])
        self.assertEqual(self.session()["renew"], "1")
        self.assertIn("renova sozinha até", err)
        self.assertEqual((self.state / "current_profile").read_text().strip(), "perfil-exported")

    def test_the_credentials_of_the_assume_do_not_stay_in_the_terminal(self):
        out, _ = self.ps('role sso perfil; Write-Output "K=[$env:AWS_ACCESS_KEY_ID] E=[$env:AWS_CREDENTIAL_EXPIRATION]"',
                         AWS_ACCESS_KEY_ID="AKIAEXEMPLO")
        self.assertIn("K=[] E=[]", out)

    def test_the_first_sso_on_a_new_install_creates_the_state_folder(self):
        self.state.rmdir()
        self.ps("role sso perfil")
        self.assertEqual((self.state / "current_profile").read_text().strip(), "perfil-exported")
        self.assertEqual(self.session()["profile"], "perfil")

    def test_no_renew_flag_turns_it_off_and_is_not_passed_to_assume(self):
        text = self.messages("role sso --no-renew perfil")
        self.assertEqual(self.assume_calls(), ["assume perfil"])
        self.assertEqual(self.session()["renew"], "0")
        self.assertIn("desligada", text)

    def test_our_flags_can_come_in_any_order_and_never_reach_assume(self):
        self.ps("role sso -i --no-renew perfil -r us-east-1")
        self.assertEqual(self.assume_calls(), ["assume perfil -r us-east-1"])

    def test_a_new_sso_reopens_the_window_after_a_renewal_that_was_off(self):
        self.write_session(expires_in=60, renew="0")
        self.ps("role sso perfil")
        self.assertEqual(self.session()["renew"], "1")

    def test_a_failed_assume_shares_nothing(self):
        self.ps("role sso perfil", STUB_FAIL="1")
        self.assertFalse((self.state / "current_profile").exists())
        self.assertFalse((self.state / "session").exists())

    def test_unset_clears_state_session_and_goes_straight_to_assume(self):
        self.write_session(expires_in=3000)
        (self.state / "current_profile").write_text("g4-exported\n")
        self.ps("role sso --unset")
        self.assertEqual(self.assume_calls(), ["assume --unset"])
        self.assertFalse((self.state / "session").exists())
        self.assertFalse((self.state / "current_profile").exists())

    def test_status_prints_the_session_and_fails_without_one(self):
        self.assertIn("Nenhuma sessão", self.messages("role sso --status"))
        self.write_session(expires_in=1800)
        self.assertIn("g4: credencial válida até", self.messages("role sso --status"))
        self.assertEqual(self.assume_calls(), [])

    def test_console_accepts_and_drops_our_flags(self):
        self.ps("role console -i --no-renew perfil -r us-west-2")
        self.assertEqual(self.assume_calls(), ["assume --bp AWS -c perfil -r us-west-2"])


class ShortFlagsTest(PowerShellTestCase):
    def test_each_short_flag_does_the_same_as_its_long_form(self):
        for short, long in (("-N", "--no-renew"), ("-I", "--inactives"), ("-n", "--no-renew"), ("-i", "--inactives")):
            self.log.unlink(missing_ok=True)
            self.ps(f"role sso {short} perfil")
            short_calls = self.assume_calls()
            self.log.unlink(missing_ok=True)
            self.ps(f"role sso {long} perfil")
            self.assertEqual(short_calls, self.assume_calls())

    def test_short_no_renew_turns_renewal_off(self):
        self.ps("role sso -n perfil")
        self.assertEqual(self.session()["renew"], "0")

    def test_short_status_and_unset(self):
        self.write_session(expires_in=1800)
        (self.state / "current_profile").write_text("g4-exported\n")
        self.assertIn("g4: credencial válida até", self.messages("role sso -T"))
        self.ps("role sso -U")
        self.assertEqual(self.assume_calls(), ["assume --unset"])
        self.assertFalse((self.state / "session").exists())

    def test_squads_and_setup_short_flags_go_to_the_binary_not_to_assume(self):
        text = self.messages("role sso -S; role sso -B; role console -S")
        self.assertEqual(self.assume_calls(), [])
        self.assertEqual(text.count("terminal"), 3)


class ForgetSetupTest(PowerShellTestCase):
    """Depois do role uninstall ou do role clean-setup, o terminal esquece o que veio do .env apagado."""

    def run_command(self, command, removes):
        (self.home / ".env").write_text("ROLEROSTER_BROWSER=chrome\n")
        if removes:  # como o clean-setup: o .env e o config saem
            fake = f"function global:_AwsProfiles {{ Remove-Item -LiteralPath '{self.home / '.env'}', '{self.config}' -Force }}\n"
        else:  # cancelado: nada sai
            fake = "function global:_AwsProfiles { $global:LASTEXITCODE = 1 }\n"
        body = (fake + "$env:AWS_PROFILE = 'perfil-exported'\n" f"role {command}\n"
                'Write-Output "B=[$env:ROLEROSTER_BROWSER] C=[$env:AWS_CONFIG_FILE] P=[$env:AWS_PROFILE]"')
        out, _ = self.ps(body)
        return out

    def test_after_clean_setup_or_uninstall_the_variables_from_the_env_are_gone(self):
        for command in ("clean-setup", "uninstall"):
            self.config.write_text("[profile perfil]\n")
            self.assertIn("B=[] C=[] P=[]", self.run_command(command, removes=True), command)

    def test_a_cancelled_clean_setup_changes_nothing_in_the_terminal(self):
        out = self.run_command("clean-setup", removes=False)
        self.assertIn(f"B=[chrome] C=[{self.config}] P=[perfil-exported]", out)


class CommandHelpTest(PowerShellTestCase):
    """role sso -h e role console -h mostram a ajuda do roleroster, sem sync e sem assume; role assume -h e a do Granted."""

    def test_every_spelling_of_help_shows_ours_and_touches_nothing(self):
        for command, flag in (("sso", "-h"), ("sso", "--help"), ("sso", "-help"), ("console", "-h"), ("console", "--help")):
            text = self.messages(f"role {command} acme {flag}")
            self.assertIn(f"role {command} [termos]", text, (command, flag))
            self.assertIn("role assume -h", text, (command, flag))
        self.assertEqual(self.assume_calls(), [])
        self.assertFalse((self.state / "sync.json").exists())  # nem chegou ao sync

    def test_assume_help_is_the_granted_one(self):
        self.ps("role assume -h")
        self.assertEqual(self.assume_calls(), ["assume -h"])


class CacheAndPreviousTest(PowerShellTestCase):
    """role sso e role console pedem o sync com cache; -R busca agora; `role sso -` volta ao perfil anterior."""

    WRAP = ("function global:_AwsProfiles { Add-Content -LiteralPath $env:PROFILES_LOG -Value ('rr ' + ($args -join ' ')); "
            "& (_RoleBin) @args }\n")

    def log_profiles(self):
        self.profiles_log = self.root / "profiles.log"
        self.env["PROFILES_LOG"] = str(self.profiles_log)
        return self.WRAP

    def syncs(self):
        return [line for line in self.profiles_log.read_text().splitlines() if line.startswith("rr sync")]

    def test_sso_and_console_use_the_cache_and_refresh_skips_it_without_reaching_assume(self):
        wrap = self.log_profiles()
        self.ps(f"{wrap}role sso perfil; role sso -R perfil; role console --refresh perfil")
        self.assertEqual(self.syncs(), ["rr sync --cached", "rr sync", "rr sync"])
        self.assertEqual(self.assume_calls(), ["assume perfil", "assume perfil", "assume --bp AWS -c perfil"])

    def test_our_capital_short_flags_never_swallow_the_lowercase_ones_of_assume(self):
        """O PowerShell ignora a caixa por padrao: -s (servico), -r (regiao), -t e -u do assume nao sao -S, -R, -T e -U."""
        wrap = self.log_profiles()
        self.ps(f"{wrap}role console perfil -s ec2 -r us-west-2")
        self.assertEqual(self.syncs(), ["rr sync --cached"])
        self.assertEqual(self.assume_calls(), ["assume --bp AWS -c perfil -s ec2 -r us-west-2"])

    def test_dash_goes_back_to_the_previous_profile(self):
        self.config.write_text("[profile perfil]\nregion = us-east-1\n[profile outro]\nregion = us-east-1\n")
        (self.state / "recent").write_text("outro\nperfil\n")
        out, _ = self.ps('role sso -; Write-Output "PROFILE=$env:AWS_PROFILE"')
        self.assertEqual(self.assume_calls(), ["assume perfil"])
        self.assertIn("PROFILE=perfil-exported", out)

    def test_dash_without_a_previous_profile_stops_before_assume(self):
        self.assertIn("Ainda não há um perfil anterior", self.messages("role sso -"))
        self.assertEqual(self.assume_calls(), [])


class RenewalNoticesTest(PowerShellTestCase):
    """Os avisos de andamento (Renovando..., fim da janela de 12 h) vem desligados; as falhas sempre aparecem."""

    def prefs(self, value):
        (self.home / ".env").write_text(f"ROLEROSTER_RENEW_NOTICES={value}\n")

    def test_it_renews_in_silence_by_default(self):
        self.write_session(expires_in=60)
        text = self.messages("_AwsAutoRenew")
        self.assertEqual(self.assume_calls(), ["assume g4"])
        self.assertNotIn("Renovando", text)

    def test_the_end_of_the_window_is_silent_by_default(self):
        self.write_session(expires_in=60, renew_until_in=-10)
        self.assertNotIn("terminou", self.messages("_AwsAutoRenew"))

    def test_a_failure_is_reported_even_with_the_notices_off(self):
        self.write_session(expires_in=60)
        self.assertIn("Não consegui renovar", self.messages("_AwsAutoRenew", STUB_FAIL="1"))

    def test_turned_on_the_progress_line_is_shown(self):
        self.prefs("1")
        self.write_session(expires_in=60)
        self.assertIn("Renovando as credenciais de g4...", self.messages("_AwsAutoRenew"))

    def test_turned_on_the_end_of_the_window_is_reported(self):
        self.prefs("1")
        self.write_session(expires_in=60, renew_until_in=-10)
        self.assertIn("terminou", self.messages("_AwsAutoRenew"))

    def test_turned_off_it_stays_silent(self):
        self.prefs("0")
        self.write_session(expires_in=60, renew_until_in=-10)
        self.assertNotIn("terminou", self.messages("_AwsAutoRenew"))

    def test_the_env_file_wins_over_what_the_terminal_already_exports(self):
        self.prefs("0")
        self.write_session(expires_in=60)
        self.assertNotIn("Renovando", self.messages("_AwsAutoRenew", ROLEROSTER_RENEW_NOTICES="1"))

    def test_role_notices_changes_the_current_terminal_right_away(self):
        self.write_session(expires_in=60)
        out, err = self.ps('role notices on; Write-Output "N=$env:ROLEROSTER_RENEW_NOTICES"; _AwsAutoRenew')
        self.assertIn("N=1", out)
        self.assertIn("Renovando", out + err)
        self.assertIn("ROLEROSTER_RENEW_NOTICES=1", (self.home / ".env").read_text())


class PortabilityTest(PowerShellTestCase):
    def test_loading_prints_nothing_and_defines_the_public_function(self):
        out, err = self.ps("if (Get-Command role -CommandType Function) { 'definida' }")
        self.assertEqual((out.strip(), err.strip()), ("definida", ""))

    def test_loading_twice_wraps_the_prompt_only_once(self):
        """Recarregar (role init) nao pode empilhar o gancho: a renovacao rodaria varias vezes por prompt."""
        self.write_session(expires_in=60)
        self.ps(f". '{self.script}'; . '{self.script}'; $global:_AwsAssume = '{self.stub}'; $null = prompt")
        self.assertEqual(self.assume_calls(), ["assume g4"])

    def test_the_prompt_renews_and_still_returns_the_original_prompt_text(self):
        self.write_session(expires_in=60)
        out, _ = self.ps("$p = prompt; Write-Output (\"PROMPT=\" + $p)")
        self.assertEqual(self.assume_calls(), ["assume g4"])
        self.assertIn("PROMPT=PS ", out)

    def test_an_existing_custom_prompt_is_kept(self):
        out, _ = self.run_powershell(
            f"function prompt {{ 'meu> ' }}\n. '{self.script}'\n$p = prompt\nWrite-Output \"PROMPT=$p\"",
            self.env, load_script=False).stdout, ""
        self.assertIn("PROMPT=meu> ", out)

    def test_the_prompt_hook_keeps_the_exit_code_of_the_users_command(self):
        out, _ = self.ps("$global:LASTEXITCODE = 7; _RolePrompt; Write-Output \"rc=$LASTEXITCODE\"")
        self.assertIn("rc=7", out)

    def test_a_failure_in_the_hook_never_breaks_the_prompt(self):
        (self.state / "current_profile").mkdir()  # ler um diretorio como arquivo falha
        out, _ = self.ps("$p = prompt; Write-Output \"PROMPT=$p\"")
        self.assertIn("PROMPT=PS ", out)

    def test_unicode_glyphs_in_a_modern_terminal_and_ascii_otherwise(self):
        text = self.messages("_RoleSay ok feito; _RoleSay fail erro; _RoleSay note dica", TERM_PROGRAM="vscode")
        self.assertEqual(text.splitlines(), ["✔ feito", "✖ erro", "› dica"])
        env = {key: value for key, value in self.env.items() if key not in ("TERM_PROGRAM", "WT_SESSION")}
        done = self.run_powershell(
            "[Console]::OutputEncoding = [Text.Encoding]::GetEncoding(1252)\n_RoleSay ok feito; _RoleSay fail erro; _RoleSay note dica",
            env)
        self.assertEqual((done.stdout + done.stderr).splitlines(), ["+ feito", "x erro", "> dica"])

    def test_the_script_file_is_utf8_with_a_bom_after_the_role_init_copies_it(self):
        """O Windows PowerShell 5.1 le arquivo sem BOM como ANSI e estraga os acentos das mensagens."""
        self.assertTrue(self.script.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertIn("não está instalado", self.messages("$global:_AwsAssume = ''; role assume x"))


class ConsoleModesTest(PowerShellTestCase):
    """role console: perfil fixo (padrao), um perfil por conta ou janela visitante."""

    def setUp(self):
        super().setUp()
        self.browser_log = self.home / "browser.log"
        if WINDOWS:
            self.browser = self.home / "fake_browser.bat"
            self.browser.write_text(f'@echo off\r\necho %* >> "{self.browser_log}"\r\n')
        else:
            self.browser = self.home / "fake_browser.sh"
            self.browser.write_text(f'#!/bin/sh\necho "$@" >> "{self.browser_log}"\n')
            self.browser.chmod(0o755)

    def prefs(self, **values):
        (self.home / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    def browser_calls(self, expected, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if self.browser_log.exists() and len(self.browser_log.read_text().splitlines()) >= expected:
                break
            time.sleep(0.1)
        return self.browser_log.read_text().splitlines() if self.browser_log.exists() else []

    def guest(self):
        self.prefs(ROLEROSTER_CONSOLE_MODE="guest", ROLEROSTER_BROWSER="chrome", ROLEROSTER_BROWSER_PATH=self.browser)

    def test_default_is_a_fixed_profile_named_aws(self):
        self.ps("role console perfil")
        self.assertEqual(self.assume_calls(), ["assume --bp AWS -c perfil"])

    def test_the_profile_name_comes_from_the_env_file(self):
        self.prefs(ROLEROSTER_CONSOLE_MODE="profile", ROLEROSTER_CONSOLE_PROFILE="Contas")
        self.ps("role console perfil")
        self.assertEqual(self.assume_calls(), ["assume --bp Contas -c perfil"])

    def test_one_profile_per_account_is_granted_default_without_bp(self):
        self.prefs(ROLEROSTER_CONSOLE_MODE="account")
        self.ps("role console perfil")
        self.assertEqual(self.assume_calls(), ["assume -c perfil"])

    def test_firefox_always_uses_the_granted_containers(self):
        self.prefs(ROLEROSTER_BROWSER="firefox", ROLEROSTER_CONSOLE_MODE="guest")
        self.ps("role console perfil")
        self.assertEqual(self.assume_calls(), ["assume -c perfil"])

    def test_the_env_file_wins_over_what_the_terminal_already_exports(self):
        self.prefs(ROLEROSTER_CONSOLE_MODE="account")
        self.ps("role console perfil", ROLEROSTER_CONSOLE_MODE="guest")
        self.assertEqual(self.assume_calls(), ["assume -c perfil"])

    def test_guest_gets_the_url_from_granted_and_opens_an_isolated_window(self):
        self.guest()
        out, err = self.ps("role console perfil -r us-west-2")
        self.assertEqual(self.assume_calls(), ["assume perfil -r us-west-2 -u"])
        calls = self.browser_calls(1)
        self.assertEqual(len(calls), 1, err)
        self.assertIn("https://signin.example/console?token=abc", calls[0])
        self.assertIn("--user-data-dir=", calls[0])
        self.assertNotIn("token=abc", out + err)  # a URL nao vaza para o terminal

    def test_each_guest_window_gets_its_own_data_directory(self):
        self.guest()
        self.ps("role console perfil; role console perfil")
        dirs = {part for call in self.browser_calls(2) for part in call.split() if part.startswith("--user-data-dir=")}
        self.assertEqual(len(dirs), 2)

    def test_guest_never_touches_the_current_terminal_credentials(self):
        self.guest()
        out, _ = self.ps('$env:AWS_PROFILE = "em-uso"; role console perfil; Write-Output "PROFILE=$env:AWS_PROFILE"')
        self.assertIn("PROFILE=em-uso", out)

    def test_guest_without_a_url_from_granted_explains_and_opens_nothing(self):
        self.guest()
        text = self.messages("role console perfil", STUB_URL="nao-e-uma-url")
        self.assertIn("não devolveu a URL", text)
        self.assertEqual(self.browser_calls(1, timeout=1), [])

    def test_guest_without_a_configured_browser_points_to_role_browser(self):
        self.prefs(ROLEROSTER_CONSOLE_MODE="guest")
        self.assertIn("role browser", self.messages("role console perfil"))

    def test_guest_when_the_assume_fails_stops_without_opening_anything(self):
        self.guest()
        self.ps("role console perfil", STUB_FAIL="1")
        self.assertEqual(self.browser_calls(1, timeout=1), [])


class RoleDispatchTest(PowerShellTestCase):
    def test_assume_runs_in_this_terminal(self):
        out, _ = self.ps('role assume perfil -r us-east-1; Write-Output "PROFILE=$env:AWS_PROFILE"')
        self.assertEqual(self.assume_calls(), ["assume perfil -r us-east-1"])
        self.assertIn("PROFILE=perfil", out)

    def test_other_commands_go_to_the_roleroster_binary(self):
        text = self.messages("role --version; role status")
        self.assertIn(f"roleroster {__version__}", text)
        self.assertIn("Nenhuma sessão", text)
        self.assertEqual(self.assume_calls(), [])

    def test_role_init_reloads_the_script_in_this_terminal(self):
        shell_dir = self.home / "shell"
        shell_dir.mkdir()
        shutil.copy(self.script, shell_dir / "roleroster.ps1")  # o que o role init instala
        out, err = self.ps("$before = $global:_RoleLoads; role init --dry-run --shell powershell | Out-Null; "
                           'Write-Output "LOADS=$($global:_RoleLoads - $before)"')
        self.assertIn("LOADS=1", out)
        self.assertNotIn("novo terminal", out + err)  # nada de pedir terminal novo com a funcao ja carregada

    def test_role_init_passes_its_exit_code_on(self):
        out, _ = self.ps("role init --shell invalido | Out-Null; Write-Output \"FIM=$LASTEXITCODE\"")
        self.assertIn("FIM=2", out)

    def test_tells_granted_not_to_offer_its_own_alias(self):
        out, _ = self.ps('Write-Output "g=$env:GRANTED_ALIAS_CONFIGURED"')
        self.assertIn("g=true", out)


class LoadFilesTest(PowerShellTestCase):
    def setUp(self):
        super().setUp()
        for key in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
            del self.env[key]
        (self.home / ".env").write_text(
            'CONFLUENCE_BASE_URL=x\n AWS_CONFIG_FILE="~/.aws/config_teste"\nexport AWS_SHARED_CREDENTIALS_FILE=/tmp/cred_x\n',
            encoding="utf-8")

    def test_exports_only_the_aws_files_expanding_the_tilde_and_ignoring_spaces_and_quotes(self):
        out, _ = self.ps('Write-Output "h=$HOME"; Write-Output "c=$env:AWS_CONFIG_FILE"; '
                         'Write-Output "k=$env:AWS_SHARED_CREDENTIALS_FILE"; Write-Output "b=$env:CONFLUENCE_BASE_URL"')
        home = next(line for line in out.splitlines() if line.startswith("h="))[2:]  # o $HOME que o PowerShell enxerga
        self.assertIn("c=" + home.replace("\\", "/") + "/.aws/config_teste", out.replace("\\", "/"))
        self.assertIn("k=/tmp/cred_x", out)
        self.assertIn("b=", out)
        self.assertNotIn("b=x", out)

    def test_what_is_already_exported_wins(self):
        out, _ = self.ps('Write-Output "c=$env:AWS_CONFIG_FILE"', AWS_CONFIG_FILE="/ja/exportado")
        self.assertIn("c=/ja/exportado", out)

    def test_a_commented_line_is_not_exported(self):
        (self.home / ".env").write_text("# AWS_CONFIG_FILE=/comentado\n")
        out, _ = self.ps('Write-Output "c=[$env:AWS_CONFIG_FILE]"')
        self.assertIn("c=[]", out)

    def test_an_env_file_with_accents_is_read_as_utf8(self):
        (self.home / ".env").write_text("ROLEROSTER_CONSOLE_PROFILE=Conexão\n", encoding="utf-8")
        out, _ = self.ps('Write-Output "p=$env:ROLEROSTER_CONSOLE_PROFILE"')
        self.assertIn("p=Conexão", out)


class LocalGrantedTest(PowerShellTestCase):
    """O role init instala o Granted numa pasta propria, que pode nao estar no PATH."""

    def setUp(self):
        super().setUp()
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()
        if WINDOWS:
            self.local = self.fake_home / "AppData" / "Local" / "roleroster" / "bin"
            self.names = ("assume.ps1", "assumego.exe", "granted.exe")
            self.env["LOCALAPPDATA"] = str(self.fake_home / "AppData" / "Local")
        else:
            self.local = self.fake_home / ".local" / "bin"
            self.names = ("assume.ps1", "assumego", "granted")
        self.env["HOME"] = str(self.fake_home)
        self.env["USERPROFILE"] = str(self.fake_home)
        self.local.mkdir(parents=True)
        for name in self.names:
            (self.local / name).write_text("")

    def load(self, body, path=None):
        env = {**self.env, "PATH": path or os.pathsep.join([SCRIPTS_DIR, os.environ.get("PATH", "")])}
        return self.run_powershell(body, env).stdout.strip()

    def test_the_local_folder_is_added_to_the_path_and_assume_is_found_there(self):
        out = self.load('Write-Output $global:_AwsAssume; Write-Output $env:PATH')
        assume, path = out.splitlines()
        self.assertTrue(os.path.samefile(assume, self.local / "assume.ps1"), assume)  # no Windows o tmp tem nome curto (RUNNER~1)
        self.assertTrue(path.endswith(os.pathsep + str(self.local)))

    def test_the_path_is_left_alone_when_granted_is_not_there(self):
        for name in self.names:
            (self.local / name).unlink()
        self.assertNotIn(str(self.local), self.load("Write-Output $env:PATH"))

    def test_the_folder_is_not_added_twice(self):
        path = os.pathsep.join([SCRIPTS_DIR, os.environ.get("PATH", ""), str(self.local)])
        self.assertEqual(self.load("Write-Output $env:PATH", path=path).count(str(self.local)), 1)


class MissingGrantedTest(PowerShellTestCase):
    """Sem o Granted o role avisa em portugues em vez de mostrar um erro de arquivo."""

    def setUp(self):
        super().setUp()
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()
        self.env["HOME"] = str(self.fake_home)
        self.env["USERPROFILE"] = str(self.fake_home)
        self.env["LOCALAPPDATA"] = str(self.fake_home / "AppData" / "Local")

    def load(self, body):
        done = self.run_powershell(body, self.env)
        return done.stdout, done.stderr

    def test_role_assume_says_granted_is_missing(self):
        out, err = self.load('role assume algo; Write-Output "rc=$LASTEXITCODE"')
        self.assertIn("Granted não está instalado", out + err)
        self.assertIn("role init", out + err)
        self.assertIn("rc=1", out)

    def test_sso_stops_after_the_sync_and_before_choosing_a_profile(self):
        body = ("function _AwsSync { Write-Output 'sync-ok'; $global:_RoleOk = $true }\n"
                "function _AwsChoose { Write-Output 'escolheu' }\n"
                'role sso; Write-Output "rc=$LASTEXITCODE"')
        out, err = self.load(body)
        self.assertIn("sync-ok", out)
        self.assertNotIn("escolheu", out)
        self.assertIn("rc=1", out)
        self.assertIn("Granted não está instalado", out + err)

    def test_console_stops_the_same_way(self):
        body = ("function _AwsSync { $global:_RoleOk = $true }\n"
                "function _AwsChoose { Write-Output 'escolheu' }\n"
                'role console; Write-Output "rc=$LASTEXITCODE"')
        out, _ = self.load(body)
        self.assertNotIn("escolheu", out)
        self.assertIn("rc=1", out)

    def test_granted_installed_after_the_terminal_opened_is_found_on_the_next_use(self):
        local = self.fake_home / "AppData" / "Local" / "roleroster" / "bin" if WINDOWS else self.fake_home / ".local" / "bin"
        body = (f"$null = _AwsNeedGranted 6>$null; Write-Output \"antes=$(_AwsNeedGranted 6>$null)\"\n"
                f"New-Item -ItemType Directory -Force -Path '{local}' | Out-Null\n"
                f"Set-Content -LiteralPath '{local / 'assume.ps1'}' -Value ''\n"
                'Write-Output "depois=$(_AwsNeedGranted)"')
        out, _ = self.load(body)
        self.assertIn("antes=False", out)
        self.assertIn("depois=True", out)


@unittest.skipUnless(WINDOWS, "so o Windows tem o Windows PowerShell 5.1")
class WindowsPowerShellVersionTest(unittest.TestCase):
    def test_the_script_parses_in_windows_powershell_5_1(self):
        exe = shutil.which("powershell")
        if not exe:
            self.skipTest("powershell.exe nao encontrado")
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "roleroster.ps1"
            copy.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8-sig")
            command = ("$e = $null; $t = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                       f"'{copy}', [ref]$t, [ref]$e); if ($e.Count) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}")
            done = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", command],
                                  capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class ScriptPackagingTest(unittest.TestCase):
    def test_the_packaged_script_has_no_bom_and_the_installed_copy_does(self):
        self.assertFalse(SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"))
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            old = os.environ.get("ROLEROSTER_HOME")
            os.environ["ROLEROSTER_HOME"] = str(home)
            try:
                target = init.install_script("powershell")
            finally:
                if old is None:
                    del os.environ["ROLEROSTER_HOME"]
                else:
                    os.environ["ROLEROSTER_HOME"] = old
            self.assertTrue(target.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(target.read_text(encoding="utf-8-sig"), SCRIPT.read_text(encoding="utf-8"))


def _add_windows_powershell_variant():
    """As mesmas classes de teste, tambem no Windows PowerShell 5.1 (`powershell`, so no Windows)."""
    for name, cls in list(globals().items()):
        if isinstance(cls, type) and issubclass(cls, PowerShellTestCase) and cls is not PowerShellTestCase:
            globals()["WindowsPowerShell" + name] = type("WindowsPowerShell" + name, (cls,), {"SHELL_NAME": "powershell"})


_add_windows_powershell_variant()


if __name__ == "__main__":
    unittest.main()

"""O cache do sync: duracao escolhida, quando o ultimo sync ainda vale e o que cada pagina tinha."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import assert_mode  # noqa: E402

from roleroster import synccache  # noqa: E402


class DurationTest(unittest.TestCase):
    def test_the_offered_choices_and_their_seconds(self):
        for value, seconds, _, _ in synccache.CHOICES:
            self.assertEqual(synccache.parse_duration(value), seconds, value)

    def test_minutes_and_hours_in_the_usual_spellings(self):
        for text, seconds in (("30m", 1800), ("30 min", 1800), ("2h", 7200), (" 12H ", 43200), ("90m", 5400)):
            self.assertEqual(synccache.parse_duration(text), seconds, text)

    def test_no_cache_words(self):
        for text in ("sempre", "0", "off", "nunca", "SEMPRE"):
            self.assertEqual(synccache.parse_duration(text), 0, text)

    def test_garbage_and_more_than_24_hours_are_invalid(self):
        for text in ("", "x", "12", "25h", "0m", "1d", "-1h", "1.5h"):
            self.assertIsNone(synccache.parse_duration(text), text)

    def test_canonical_is_what_goes_to_the_env_file(self):
        self.assertEqual(synccache.canonical("60m"), "1h")
        self.assertEqual(synccache.canonical("90 min"), "90m")
        self.assertEqual(synccache.canonical("nunca"), "sempre")
        self.assertIsNone(synccache.canonical("amanha"))

    def test_a_broken_value_falls_back_to_the_default(self):
        self.assertEqual(synccache.seconds_or_default("estragado"), 12 * 3600)
        self.assertEqual(synccache.seconds_or_default("sempre"), 0)

    def test_describe(self):
        self.assertEqual(synccache.describe(0), "sem cache")
        self.assertEqual(synccache.describe(600), "10 min")
        self.assertEqual(synccache.describe(43200), "12 h")
        self.assertEqual(synccache.describe(5400), "90 min")


class StateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"ROLEROSTER_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)


class FreshTest(StateCase):
    def test_a_recent_sync_with_the_same_key_is_fresh(self):
        synccache.remember("k", 42, now=1000)
        state = synccache.fresh("k", 600, now=1500)
        self.assertEqual((state["at"], state["profiles"]), (1000, 42))

    def test_expired_another_key_or_no_cache_is_not_fresh(self):
        synccache.remember("k", 42, now=1000)
        self.assertIsNone(synccache.fresh("k", 600, now=1600))
        self.assertIsNone(synccache.fresh("outra", 600, now=1100))
        self.assertIsNone(synccache.fresh("k", 0, now=1100))

    def test_a_clock_that_went_back_does_not_make_the_cache_eternal(self):
        synccache.remember("k", 1, now=5000)
        self.assertIsNone(synccache.fresh("k", 600, now=4000))

    def test_nothing_saved_a_broken_file_or_another_format_is_no_cache(self):
        self.assertIsNone(synccache.fresh("k", 600))
        synccache.state_path().parent.mkdir(parents=True, exist_ok=True)
        synccache.state_path().write_text("{nao e json")
        self.assertIsNone(synccache.fresh("k", 600))
        synccache.state_path().write_text(json.dumps({"format": 99, "key": "k", "at": 1}))
        self.assertIsNone(synccache.fresh("k", 600, now=2))

    def test_the_state_file_is_private(self):
        synccache.remember("k", 1)
        assert_mode(self, synccache.state_path(), 0o600)

    def test_a_disk_that_cannot_be_written_never_breaks_the_command(self):
        with mock.patch.object(synccache, "_write", side_effect=OSError("disco cheio")):
            synccache.remember("k", 1)
            synccache.note_result("cache")
            synccache.save_pages({}, {})

    def test_clear_forgets_the_last_sync(self):
        synccache.remember("k", 1, now=1000)
        synccache.clear()
        self.assertIsNone(synccache.fresh("k", 600, now=1001))
        self.assertIsNone(synccache.last_fetch())

    def test_the_key_changes_with_any_part_and_with_the_version(self):
        base = synccache.make_key(squads=["1"], inactives=False)
        self.assertEqual(base, synccache.make_key(inactives=False, squads=["1"]))
        self.assertNotEqual(base, synccache.make_key(squads=["1"], inactives=True))
        with mock.patch.object(synccache, "__version__", "9.9.9"):
            self.assertNotEqual(base, synccache.make_key(squads=["1"], inactives=False))


class LastResultTest(StateCase):
    def test_served_from_cache_only_right_after_a_cache_hit(self):
        synccache.note_result("cache", now=1000)
        self.assertTrue(synccache.served_from_cache(now=1010))
        self.assertFalse(synccache.served_from_cache(now=1000 + synccache.RECENT_RESULT + 1))
        synccache.note_result("fetch", now=1020)
        self.assertFalse(synccache.served_from_cache(now=1021))

    def test_a_new_result_keeps_the_time_of_the_last_fetch(self):
        synccache.remember("k", 3, now=1000)
        synccache.note_result("failed", now=2000)
        self.assertEqual(synccache.last_fetch(), 1000)
        self.assertEqual(synccache.fresh("k", 5000, now=2001)["profiles"], 3)


class PagesTest(StateCase):
    CONTEXT = synccache.context_for("https://acme.atlassian.net", "Switch Role")

    def test_pages_come_back_only_with_the_same_context(self):
        pages = {"1": {"version": 3, "profiles": [{"profile": "a"}]}}
        synccache.save_pages(self.CONTEXT, pages)
        self.assertEqual(synccache.load_pages(self.CONTEXT), pages)
        other = synccache.context_for("https://acme.atlassian.net", "Acessos AWS")
        self.assertEqual(synccache.load_pages(other), {})

    def test_a_new_version_of_roleroster_reads_the_pages_again(self):
        synccache.save_pages(self.CONTEXT, {"1": {"version": 1}})
        with mock.patch.object(synccache, "__version__", "9.9.9"):
            self.assertEqual(synccache.load_pages(synccache.context_for("https://acme.atlassian.net", "Switch Role")), {})


if __name__ == "__main__":
    unittest.main()

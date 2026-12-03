"""A configuracao em rascunho: grava tudo no fim, ou nada se for cancelada no meio."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from roleroster import confluence, staging


class TransactionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env_path = self.root / ".env"
        self.config = self.root / "config"
        patch = mock.patch.dict(os.environ, {"JA_EXISTIA": "1"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_everything_is_written_at_the_end_and_in_order(self):
        order = []
        with staging.transaction():
            confluence.save_env({"A": "1", "B": "2"}, path=self.env_path)
            confluence.save_env({}, remove=("B",), path=self.env_path)
            staging.write_text(self.config, "[profile x]\n")
            staging.defer(lambda: order.append(self.config.exists() and self.env_path.exists()))
            self.assertFalse(self.env_path.exists())
            self.assertFalse(self.config.exists())
            self.assertEqual(os.environ["A"], "1")  # quem esta dentro ja enxerga a resposta
            self.assertEqual(staging.read_text(self.config), "[profile x]\n")
            self.assertTrue(staging.exists(self.config))
        self.assertEqual(self.env_path.read_text(), "A=1\n")
        self.assertEqual(self.config.read_text(), "[profile x]\n")
        self.assertEqual(order, [True])  # as acoes rodam depois dos arquivos

    def test_a_cancelled_transaction_writes_nothing_and_restores_the_environment(self):
        ran = []
        with self.assertRaises(KeyboardInterrupt):
            with staging.transaction():
                confluence.save_env({"NOVA": "x", "JA_EXISTIA": "2"}, path=self.env_path)
                confluence.save_env({}, remove=("JA_EXISTIA",), path=self.env_path)
                staging.write_text(self.config, "texto")
                staging.defer(lambda: ran.append(1))
                raise KeyboardInterrupt
        self.assertFalse(self.env_path.exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(ran, [])
        self.assertNotIn("NOVA", os.environ)
        self.assertEqual(os.environ["JA_EXISTIA"], "1")
        self.assertTrue(staging.discarded())

    def test_an_error_in_the_middle_also_discards(self):
        with self.assertRaises(RuntimeError):
            with staging.transaction():
                staging.write_text(self.config, "texto")
                raise RuntimeError("falhou")
        self.assertFalse(self.config.exists())

    def test_nothing_staged_is_not_reported_as_discarded(self):
        with self.assertRaises(KeyboardInterrupt):
            with staging.transaction():
                raise KeyboardInterrupt
        self.assertFalse(staging.discarded())

    def test_a_nested_transaction_joins_the_outer_one(self):
        with self.assertRaises(KeyboardInterrupt):
            with staging.transaction():
                with staging.transaction():
                    confluence.save_env({"A": "1"}, path=self.env_path)
                self.assertFalse(self.env_path.exists())  # a de dentro nao grava sozinha
                raise KeyboardInterrupt
        self.assertFalse(self.env_path.exists())

    def test_outside_a_transaction_everything_is_written_right_away(self):
        self.assertIsNone(staging.active())
        staging.write_text(self.config, "agora")
        confluence.save_env({"A": "1"}, path=self.env_path)
        ran = []
        staging.defer(lambda: ran.append(1))
        self.assertEqual((self.config.read_text(), self.env_path.read_text(), ran), ("agora", "A=1\n", [1]))

    def test_reading_a_file_that_was_not_staged_reads_the_disk(self):
        self.config.write_text("no disco")
        with staging.transaction():
            self.assertEqual(staging.read_text(self.config), "no disco")
            self.assertEqual(staging.read_text(self.root / "nao-existe"), "")


if __name__ == "__main__":
    unittest.main()

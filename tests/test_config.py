import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from decisionrag.config import load_api_key


class CredentialConfigTests(unittest.TestCase):
    def test_dotenv_key_loads_without_execution_or_environment_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("OPENROUTER_API_KEY='literal-$(echo nope)-${UNKNOWN}'\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_api_key(path), "literal-$(echo nope)-${UNKNOWN}")
                self.assertNotIn("OPENROUTER_API_KEY", os.environ)

    def test_environment_takes_precedence_over_dotenv(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("OPENROUTER_API_KEY=file-key\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "environment-key"}):
                self.assertEqual(load_api_key(path), "environment-key")

    def test_missing_or_blank_key_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                    load_api_key(path)
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": " "}):
                with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                    load_api_key(path)


if __name__ == "__main__":
    unittest.main()

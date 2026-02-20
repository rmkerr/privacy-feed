from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from privacy_feed.config import load_settings
from privacy_feed.db import Database
from privacy_feed.translation import ExcerptTranslator


class TranslationTests(unittest.TestCase):
    def test_skips_without_api_key(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / ".env").write_text(
                "PRIVACY_FEED_DB_PATH=./data.db\nPRIVACY_FEED_TRANSLATION_ENABLED=true\n",
                encoding="utf-8",
            )
            settings = load_settings(root)
            db = Database(settings.database_path)
            self.addCleanup(db.close)
            db.init_db()
            translator = ExcerptTranslator(settings, db)
            translated, provider = translator.translate("Bonjour tout le monde", "fr")
            self.assertIsNone(translated)
            self.assertIsNone(provider)

    def test_cache_hit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / ".env").write_text("PRIVACY_FEED_DB_PATH=./data.db\n", encoding="utf-8")
            settings = load_settings(root)
            db = Database(settings.database_path)
            self.addCleanup(db.close)
            db.init_db()
            translator = ExcerptTranslator(settings, db)

            text = "Hola privacidad"
            text_hash = translator._hash_text(text)
            db.put_cache_translation(text_hash, "es", "Hello privacy", "openai")

            translated, provider = translator.translate(text, "es")
            self.assertEqual(translated, "Hello privacy")
            self.assertEqual(provider, "openai")


if __name__ == "__main__":
    unittest.main()

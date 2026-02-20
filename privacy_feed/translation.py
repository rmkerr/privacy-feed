from __future__ import annotations

import hashlib
import logging

import requests

from .config import Settings
from .db import Database


logger = logging.getLogger(__name__)


class ExcerptTranslator:
    provider_name = "openai"

    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db

    def _hash_text(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def translate(self, text: str, source_lang: str | None) -> tuple[str | None, str | None]:
        if not self.settings.translation_enabled:
            return None, None
        if not text.strip():
            return None, None

        text_hash = self._hash_text(text)
        cached = self.db.get_cache_translation(text_hash)
        if cached:
            return cached["translated_text"], cached["provider"]

        if not self.settings.openai_api_key:
            logger.warning("OPENAI_API_KEY missing; skipping translation")
            return None, None

        payload = {
            "model": self.settings.translation_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Translate the provided excerpt into concise, faithful English. Return only translated text.",
                },
                {
                    "role": "user",
                    "content": text[:2000],
                },
            ],
            "temperature": 0,
        }
        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
            "Content-Type": "application/json",
        }

        try:
            response = requests.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=30,
            )
            if response.status_code >= 400:
                logger.warning("translation request failed status=%s", response.status_code)
                return None, None
            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                return None, None
            translated = choices[0].get("message", {}).get("content", "").strip()
            if not translated:
                return None, None
            self.db.put_cache_translation(text_hash, source_lang, translated, self.provider_name)
            return translated, self.provider_name
        except requests.RequestException:
            logger.exception("translation request error")
            return None, None

from __future__ import annotations

import hashlib
import json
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


class ReviewAssistant:
    provider_name = "openai"

    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(self, title: str, excerpt: str | None, body_text: str | None) -> tuple[str | None, str | None]:
        if not self.settings.openai_api_key:
            return None, None

        context = (excerpt or body_text or "").strip()
        if not (title or context):
            return None, None

        payload = {
            "model": self.settings.assist_model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are helping an editor triage privacy-policy news. "
                        "Return strict JSON with keys summary and angle. "
                        "summary should be <= 40 words. angle should be <= 30 words."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "title": (title or "")[:300],
                            "excerpt": (excerpt or "")[:1200],
                            "body_text": (body_text or "")[:2200],
                        }
                    ),
                },
            ],
            "temperature": 0.2,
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
                logger.warning("assist request failed status=%s", response.status_code)
                return None, None

            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                return None, None

            content = choices[0].get("message", {}).get("content", "").strip()
            if not content:
                return None, None

            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                return content[:240], None

            summary = (parsed.get("summary") or "").strip()[:400] or None
            angle = (parsed.get("angle") or "").strip()[:300] or None
            return summary, angle
        except requests.RequestException:
            logger.exception("assist request error")
            return None, None


class PageSummarizer:
    provider_name = "openai"

    def __init__(self, settings: Settings):
        self.settings = settings

    def generate_english_summary(self, title: str, page_text: str | None) -> str | None:
        if not self.settings.openai_api_key:
            return None

        context = (page_text or "").strip()
        if not (title or context):
            return None

        payload = {
            "model": self.settings.page_summary_model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You summarize policy/news pages for editors. "
                        "Write the summary in English even if source text is another language. "
                        "Output 1 to 3 short paragraphs and nothing else."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "title": (title or "")[:400],
                            "page_text": context[:14000],
                        }
                    ),
                },
            ],
            "temperature": 0.2,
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
                timeout=40,
            )
            if response.status_code >= 400:
                logger.warning("page summary request failed status=%s", response.status_code)
                return None

            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                return None

            content = choices[0].get("message", {}).get("content", "").strip()
            if not content:
                return None

            return content[:2500]
        except requests.RequestException:
            logger.exception("page summary request error")
            return None

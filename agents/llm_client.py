"""
DevSquad AI - Groq LLM Client
Shared by all 7 agents. Wraps the Groq SDK (same interface as Project 1 CodePilot AI).
Supports Llama 3.3 70B, Qwen, and other Groq-hosted models.
"""
import json
import re
import time
import logging
from config import Config

logger = logging.getLogger(__name__)

try:
    from groq import Groq
    GROQ_AVAILABLE = True
except ImportError:
    GROQ_AVAILABLE = False
    logger.warning("groq package not installed. Run: pip install groq")


class GeminiClient:
    """
    Named GeminiClient for backward compatibility with all agent imports,
    but backed by Groq under the hood.
    """

    def __init__(self):
        if not GROQ_AVAILABLE:
            raise RuntimeError(
                "groq package is not installed. Run: pip install groq"
            )
        if not Config.GROQ_API_KEY:
            raise RuntimeError(
                "GROQ_API_KEY is not configured. Add it to your .env file."
            )
        self.client = Groq(api_key=Config.GROQ_API_KEY, max_retries=3)
        self.model = Config.GROQ_MODEL
        self._retry_delays = [5, 15, 30]

    def chat(self, system_prompt: str, user_prompt: str,
             temperature: float = 0.3, max_tokens: int = 8192) -> str:
        """
        Send a system + user prompt to Groq and return the assistant text.
        Retries on rate-limit (HTTP 429).
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ]
        last_exc = None
        for delay in [0] + self._retry_delays:
            if delay:
                logger.info("Retrying Groq after %ds…", delay)
                time.sleep(delay)
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                return response.choices[0].message.content
            except Exception as exc:
                last_exc = exc
                status = getattr(exc, "status_code", None)
                if status == 429 or "rate" in str(exc).lower():
                    logger.warning("Rate limited by Groq, retrying…")
                    continue
                logger.error("Groq API error: %s", exc)
                raise
        raise last_exc

    def chat_structured(self, system_prompt: str, user_prompt: str,
                        temperature: float = 0.2) -> dict:
        """Chat and parse the response as JSON."""
        raw = self.chat(system_prompt, user_prompt, temperature=temperature)
        return self.parse_json(raw)

    def parse_json(self, text: str) -> dict:
        """Extract the first JSON object from an LLM response."""
        # Strip reasoning blocks emitted by thinking models (e.g. Qwen3)
        text = re.sub(r"<think>[\s\S]*?</think>", "", text)
        # Strip markdown fences
        text = re.sub(r"```(?:json)?\s*", "", text)
        text = text.replace("```", "").strip()

        # Try direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Find first { ... } block
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        logger.warning("Could not parse Groq response as JSON:\n%s", text[:500])
        return {"raw_response": text, "parse_error": True}

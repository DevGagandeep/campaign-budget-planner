from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class AIError(RuntimeError):
    """Safe-to-display provider or response error (never contains credentials)."""


def _load_env_file() -> None:
    path = Path(__file__).resolve().parents[3] / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class ChatCompletionsProvider:
    """Small OpenAI-compatible HTTP client; works with OpenAI and compatible hosts."""

    def __init__(self, *, base_url: str, model: str, api_key: str = "", timeout: float = 30, retries: int = 2):
        if not model:
            raise AIError("Set AI_MODEL in the environment or .env file.")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.api_key = model, api_key
        self.timeout, self.retries = max(1.0, timeout), max(0, retries)

    @classmethod
    def from_env(cls) -> "ChatCompletionsProvider":
        _load_env_file()
        provider = os.getenv("AI_PROVIDER", "openai_compatible").strip().lower()
        if provider not in {"openai", "openai_compatible", "ollama"}:
            raise AIError("AI_PROVIDER must be openai, openai_compatible, or ollama.")
        default_url = "http://localhost:11434/v1" if provider == "ollama" else "https://api.openai.com/v1"
        key = os.getenv("AI_API_KEY", "")
        if provider != "ollama" and not key:
            raise AIError("Set AI_API_KEY in the environment or .env file before using AI features.")
        try:
            timeout = float(os.getenv("AI_TIMEOUT_SECONDS", "30"))
            retries = int(os.getenv("AI_MAX_RETRIES", "2"))
        except ValueError as exc:
            raise AIError("AI_TIMEOUT_SECONDS and AI_MAX_RETRIES must be numbers.") from exc
        return cls(base_url=os.getenv("AI_BASE_URL", default_url), model=os.getenv("AI_MODEL", ""), api_key=key, timeout=timeout, retries=retries)

    def complete_json(self, *, system: str, user: str, schema_name: str, schema: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps({
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": schema_name, "strict": True, "schema": schema}},
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.url, data=payload, headers=headers, method="POST")
        for attempt in range(self.retries + 1):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    body = json.loads(response.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                result = json.loads(content)
                validate_schema(result, schema)
                return result
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= exc.code < 600
                if retryable and attempt < self.retries:
                    time.sleep(min(2 ** attempt, 4))
                    continue
                detail = ""
                try:
                    error_body = json.loads(exc.read().decode("utf-8"))
                    raw_detail = error_body.get("error", {}).get("message", "") if isinstance(error_body, dict) else ""
                    if isinstance(raw_detail, str):
                        detail = raw_detail.replace(self.api_key, "[redacted]") if self.api_key else raw_detail
                        detail = re.sub(r"(?i)bearer\s+\S+", "Bearer [redacted]", detail)
                        detail = " ".join(detail.split())[:240]
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
                suffix = f": {detail}" if detail else ""
                raise AIError(f"AI provider returned HTTP {exc.code}{suffix}.") from None
            except (TimeoutError, URLError):
                if attempt < self.retries:
                    time.sleep(min(2 ** attempt, 4))
                    continue
                raise AIError("AI provider request failed after retries (network or timeout).") from None
            except (KeyError, IndexError, TypeError, json.JSONDecodeError):
                raise AIError("AI provider returned an invalid JSON response.") from None
        raise AIError("AI provider request failed.")


def validate_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Validate the JSON-schema subset emitted by this package without dependencies."""
    kind = schema.get("type")
    if isinstance(kind, list):
        choices = [candidate for candidate in kind if candidate == "null" and value is None or candidate != "null" and _matches_type(value, candidate)]
        if not choices:
            raise AIError(f"AI response failed schema validation at {path}.")
        kind = choices[0]
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "number": (int, float), "integer": int}
    if kind == "null":
        if value is not None:
            raise AIError(f"AI response failed schema validation at {path}.")
        return
    expected = types.get(kind)
    if expected and (not isinstance(value, expected) or (kind in {"number", "integer"} and isinstance(value, bool))):
        raise AIError(f"AI response failed schema validation at {path}.")
    if kind == "number" and not math.isfinite(value):
        raise AIError(f"AI response failed schema validation at {path}.")
    if "enum" in schema and value not in schema["enum"]:
        raise AIError(f"AI response failed schema validation at {path}.")
    if kind == "object":
        props = schema.get("properties", {})
        if any(key not in value for key in schema.get("required", [])) or (schema.get("additionalProperties") is False and set(value) - set(props)):
            raise AIError(f"AI response failed schema validation at {path}.")
        for key, child in props.items():
            if key in value:
                validate_schema(value[key], child, f"{path}.{key}")
    if kind == "array":
        for i, item in enumerate(value):
            validate_schema(item, schema["items"], f"{path}[{i}]")


def _matches_type(value: Any, kind: str) -> bool:
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "number": (int, float), "integer": int}
    expected = types.get(kind)
    valid = bool(expected and isinstance(value, expected) and not (kind in {"number", "integer"} and isinstance(value, bool)))
    if valid and kind == "number":
        return math.isfinite(value)
    return valid


"""Minimal Ollama client with the same shape as anthropic's `client.messages.create`,
so the AI fixer works unchanged with a free local model. Uses only the standard library."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from types import SimpleNamespace

DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:7b"


class OllamaError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class OllamaClient:
    def __init__(self, host: str = None, timeout: int = 600):
        host = host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
        self.host = host if host.startswith("http") else f"http://{host}"
        self.timeout = timeout
        self.messages = self                      # client.messages.create(...)

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(self.host.rstrip("/") + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="ignore")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            if "not found" in str(detail).lower():
                detail = f"{detail} - download it first with:  ollama pull {payload.get('model')}"
            raise OllamaError(f"Ollama error: {detail}") from None
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise OllamaError(f"cannot reach Ollama at {self.host} ({getattr(e, 'reason', e)}) - "
                              "is the Ollama app running?") from None

    def create(self, model: str, max_tokens: int, system: str, messages: list):
        data = self._post("/api/chat", {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "stream": False,
            "format": "json",                      # constrain output to valid JSON
            "options": {"temperature": 0, "num_predict": max_tokens, "num_ctx": 16384},
        })
        return SimpleNamespace(content=[SimpleNamespace(text=data.get("message", {}).get("content", ""))])

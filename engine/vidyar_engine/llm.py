"""Unified LLM client: OpenAI-compatible (OpenAI, Gemini, OpenRouter, Groq, Ollama, LM Studio, custom) + Anthropic."""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path

import requests

from . import catalog, config
from .jobs import UserError
from .secrets_store import get_secret

log = logging.getLogger("vidyar.llm")


class LLM:
    def __init__(self, provider: str | None = None, model: str | None = None, vision: bool = False):
        s = config.load_settings()["llm"]
        self.provider = provider or s.get("provider", "ollama")
        meta = catalog.LLM_PROVIDERS.get(self.provider)
        if not meta:
            raise UserError("سرویس هوش مصنوعی ناشناخته است")
        self.meta = meta
        if meta["online"] and config.get("local_only"):
            raise UserError("حالت «فقط لوکال» فعال است. یک مدل لوکال (Ollama یا LM Studio) انتخاب کنید یا این حالت را خاموش کنید.")
        self.base = (s.get("base_url") if self.provider == "custom" else meta["base_url"]).rstrip("/")
        if self.provider == "custom" and not self.base:
            raise UserError("آدرس سرویس سفارشی را در تنظیمات وارد کنید")
        chosen = model or (s.get("vision_model") if vision and s.get("vision_model") else s.get("model"))
        self.model = chosen or (meta["suggested"][0] if meta["suggested"] else "")
        if not self.model:
            raise UserError("مدل هوش مصنوعی انتخاب نشده است (تنظیمات › هوش مصنوعی)")
        self.key = get_secret(meta["key"]) if meta.get("key") else None
        if meta.get("key") and not self.key and self.provider != "custom":
            raise UserError(f"کلید API برای {meta['name']} وارد نشده است")
        self.temperature = float(s.get("temperature", 0.3))
        self.usage = {"in": 0, "out": 0}

    # ------------------------------------------------------------------ core
    def chat(self, system: str, user: str, images: list[Path | bytes] | None = None, json_mode: bool = False,
             max_tokens: int = 4096, timeout: int = 600) -> str:
        if self.meta["compat"] == "anthropic":
            return self._anthropic(system, user, images, max_tokens, timeout)
        return self._openai(system, user, images, json_mode, max_tokens, timeout)

    def _img_b64(self, img) -> str:
        data = img if isinstance(img, (bytes, bytearray)) else Path(img).read_bytes()
        return base64.b64encode(data).decode()

    def _openai(self, system, user, images, json_mode, max_tokens, timeout) -> str:
        content: list | str = user
        if images:
            content = [{"type": "text", "text": user}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{self._img_b64(i)}"}} for i in images]
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "temperature": self.temperature, "max_tokens": max_tokens}
        if json_mode and self.provider in ("openai", "gemini", "groq", "ollama", "openrouter"):
            body["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        if self.provider == "openrouter":
            headers.update({"HTTP-Referer": "https://github.com/" + __import__("vidyar_engine").GITHUB_REPO, "X-Title": "Vidyar"})
        try:
            r = requests.post(f"{self.base}/chat/completions", json=body, headers=headers, timeout=timeout)
        except requests.ConnectionError:
            raise UserError(f"اتصال به {self.meta['name']} برقرار نشد. اگر لوکال است، مطمئن شوید برنامه آن باز است.")
        if r.status_code == 400 and "response_format" in body:
            body.pop("response_format")
            r = requests.post(f"{self.base}/chat/completions", json=body, headers=headers, timeout=timeout)
        if not r.ok:
            raise UserError(f"خطای {self.meta['name']}: {r.status_code} {r.text[:300]}")
        j = r.json()
        u = j.get("usage") or {}
        self.usage["in"] += u.get("prompt_tokens", 0)
        self.usage["out"] += u.get("completion_tokens", 0)
        return j["choices"][0]["message"]["content"] or ""

    def _anthropic(self, system, user, images, max_tokens, timeout) -> str:
        content = []
        for i in images or []:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": self._img_b64(i)}})
        content.append({"type": "text", "text": user})
        body = {"model": self.model, "system": system, "max_tokens": max_tokens, "temperature": self.temperature,
                "messages": [{"role": "user", "content": content}]}
        headers = {"x-api-key": self.key or "", "anthropic-version": "2023-06-01", "content-type": "application/json"}
        r = requests.post(f"{self.base}/messages", json=body, headers=headers, timeout=timeout)
        if not r.ok:
            raise UserError(f"خطای Claude: {r.status_code} {r.text[:300]}")
        j = r.json()
        u = j.get("usage") or {}
        self.usage["in"] += u.get("input_tokens", 0)
        self.usage["out"] += u.get("output_tokens", 0)
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")

    def chat_json(self, system: str, user: str, images=None, max_tokens: int = 4096, retries: int = 1):
        sys2 = system + "\nOnly answer with valid JSON. No markdown, no explanations."
        last = ""
        for _ in range(retries + 1):
            last = self.chat(sys2, user, images, json_mode=True, max_tokens=max_tokens)
            data = extract_json(last)
            if data is not None:
                return data
            user = user + "\n\nYour previous answer was not valid JSON. Return ONLY the JSON."
        raise UserError("پاسخ مدل هوش مصنوعی قابل خواندن نبود؛ یک مدل قوی‌تر را امتحان کنید.")

    def cost(self) -> float:
        p = config.get("pricing", {})
        return round(self.usage["in"] / 1e6 * float(p.get("llm_per_mtok_in", {}).get(self.provider, 0)) +
                     self.usage["out"] / 1e6 * float(p.get("llm_per_mtok_out", {}).get(self.provider, 0)), 4)


def extract_json(text: str):
    if not text:
        return None
    t = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        s, e = t.find(open_c), t.rfind(close_c)
        if s != -1 and e > s:
            try:
                return json.loads(t[s:e + 1])
            except Exception:
                continue
    return None


def list_models(provider: str) -> list[str]:
    meta = catalog.LLM_PROVIDERS.get(provider)
    if not meta:
        return []
    base = (config.get("llm.base_url") if provider == "custom" else meta["base_url"]).rstrip("/")
    try:
        if provider == "ollama":
            r = requests.get(base.replace("/v1", "") + "/api/tags", timeout=4)
            return [m["name"] for m in r.json().get("models", [])]
        if provider == "anthropic":
            key = get_secret("anthropic")
            r = requests.get(f"{base}/models", headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"}, timeout=10)
            return [m["id"] for m in r.json().get("data", [])] if r.ok else meta["suggested"]
        headers = {}
        key = get_secret(meta["key"]) if meta.get("key") else None
        if key:
            headers["Authorization"] = f"Bearer {key}"
        r = requests.get(f"{base}/models", headers=headers, timeout=10)
        if r.ok:
            ids = [m.get("id", "").replace("models/", "") for m in r.json().get("data", [])]
            return sorted(i for i in ids if i) or meta["suggested"]
    except Exception as e:  # noqa: BLE001
        log.info("list models failed for %s: %s", provider, e)
    return meta["suggested"]


def test(provider: str, model: str) -> dict:
    llm = LLM(provider, model)
    txt = llm.chat("You are a helpful assistant.", "Reply with the single word: OK", max_tokens=10, timeout=120)
    return {"ok": True, "reply": txt.strip()[:50], "model": llm.model}


def estimate_tokens(text: str) -> int:
    return int(len(text) / 3.2) + 1

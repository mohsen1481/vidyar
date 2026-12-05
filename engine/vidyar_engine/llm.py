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
        self.model = model or s.get("model") or (meta["suggested"][0] if meta["suggested"] else "")
        if not self.model:
            raise UserError("مدل هوش مصنوعی انتخاب نشده است (تنظیمات › هوش مصنوعی)")
        self.key = get_secret(meta["key"]) if meta.get("key") else None
        if meta.get("key") and not self.key and self.provider != "custom":
            raise UserError(f"کلید API برای {meta['name']} وارد نشده است")
        self.temperature = float(s.get("temperature", 0.3))
        self.usage = {"in": 0, "out": 0}
        self.caps = capabilities(self.provider, self.model, s)

    # ------------------------------------------------------------------ core
    def chat(self, system: str, user: str, images: list[Path | bytes] | None = None, json_mode: bool = False,
             max_tokens: int = 4096, timeout: int = 600, audios: list[tuple[bytes, str]] | None = None) -> str:
        if audios and not self.caps["audio"]:
            raise UserError("مدل انتخاب‌شده صدا را نمی‌فهمد (برای گوش دادن به کات‌ها Gemini یا یک مدل صوتی انتخاب کنید).")
        if self.meta["compat"] == "anthropic":
            return self._anthropic(system, user, images, max_tokens, timeout)
        if self.provider == "ollama":
            return self._ollama(system, user, images, json_mode, max_tokens, timeout)
        return self._openai(system, user, images, json_mode, max_tokens, timeout, audios)

    def _ollama(self, system, user, images, json_mode, max_tokens, timeout) -> str:
        """Native Ollama API so we can raise the context window (the OpenAI-compatible endpoint keeps the small
        default and silently truncates long transcripts) and force JSON output."""
        base = self.base.replace("/v1", "")
        n_ctx = int(config.get("llm.num_ctx", 0) or 0) or min(32768, max(8192, estimate_tokens(system + user) + max_tokens + 1024))
        msg = {"role": "user", "content": user}
        if images:
            msg["images"] = [self._img_b64(i) for i in images]
        body = {"model": self.model, "stream": False, "messages": [{"role": "system", "content": system}, msg],
                "options": {"temperature": self.temperature, "num_ctx": n_ctx, "num_predict": max_tokens}}
        if json_mode:
            body["format"] = "json"
        try:
            r = requests.post(f"{base}/api/chat", json=body, timeout=timeout)
        except requests.ConnectionError:
            raise UserError("اتصال به Ollama برقرار نشد. مطمئن شوید برنامه Ollama باز است.")
        if not r.ok:
            raise UserError(f"خطای Ollama: {r.status_code} {r.text[:300]}")
        j = r.json()
        self.usage["in"] += j.get("prompt_eval_count", 0) or 0
        self.usage["out"] += j.get("eval_count", 0) or 0
        return (j.get("message") or {}).get("content", "")

    def _img_b64(self, img) -> str:
        data = img if isinstance(img, (bytes, bytearray)) else Path(img).read_bytes()
        return base64.b64encode(data).decode()

    def _openai(self, system, user, images, json_mode, max_tokens, timeout, audios=None) -> str:
        content: list | str = user
        if images or audios:
            content = [{"type": "text", "text": user}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{self._img_b64(i)}"}} for i in images or []]
            content += [{"type": "input_audio", "input_audio": {"data": base64.b64encode(a).decode(), "format": fmt}}
                        for a, fmt in audios or []]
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

    @property
    def small(self) -> bool:
        """Local / small models get shorter prompts (condensed transcripts, brief guide)."""
        return not self.meta.get("online", True)

    def chat_json(self, system: str, user: str, images=None, max_tokens: int = 4096, retries: int = 1, audios=None):
        sys2 = system + "\nOnly answer with valid JSON. No markdown, no explanations."
        last = ""
        for _ in range(retries + 1):
            last = self.chat(sys2, user, images, json_mode=True, max_tokens=max_tokens, audios=audios)
            data = extract_json(last)
            if data is not None:
                return data
            user = user + "\n\nYour previous answer was not valid JSON. Return ONLY the JSON."
        raise UserError("پاسخ مدل هوش مصنوعی قابل خواندن نبود؛ یک مدل قوی‌تر را امتحان کنید.")

    def cost(self) -> float:
        p = config.get("pricing", {})
        return round(self.usage["in"] / 1e6 * float(p.get("llm_per_mtok_in", {}).get(self.provider, 0)) +
                     self.usage["out"] / 1e6 * float(p.get("llm_per_mtok_out", {}).get(self.provider, 0)), 4)


AUDIO_HINTS = ("gemini", "audio", "voxtral", "omni", "qwen2-audio", "phi-4-multimodal")
VISION_HINTS = ("gemini", "gpt-4", "gpt-5", "claude", "vl", "vision", "llava", "gemma3", "minicpm-v", "pixtral", "-4o", "o3", "o4")


def capabilities(provider: str, model: str, s: dict | None = None) -> dict:
    """Which inputs the configured model understands. User overrides (yes/no) win over heuristics."""
    s = s or config.load_settings()["llm"]
    meta = catalog.LLM_PROVIDERS.get(provider, {})
    m = (model or "").lower()
    audio = meta.get("audio") is True or (meta.get("audio") == "model" and any(h in m for h in AUDIO_HINTS))
    vision = bool(meta.get("vision")) and (provider in ("gemini", "anthropic", "openai") or any(h in m for h in VISION_HINTS))
    if s.get("audio") in ("yes", "no"):
        audio = s["audio"] == "yes"
    if s.get("vision") in ("yes", "no"):
        vision = s["vision"] == "yes"
    return {"text": True, "vision": vision, "audio": audio}


def configured() -> dict:
    """Is an AI usable right now? (provider set, key present or local server running)."""
    s = config.load_settings()["llm"]
    prov = s.get("provider", "")
    meta = catalog.LLM_PROVIDERS.get(prov)
    if not meta:
        return {"ok": False, "reason": "no_provider"}
    if meta["online"] and config.get("local_only"):
        return {"ok": False, "reason": "local_only"}
    if meta.get("key") and prov != "custom" and not get_secret(meta["key"]):
        return {"ok": False, "reason": "no_key", "provider": prov}
    model = s.get("model") or (meta["suggested"][0] if meta["suggested"] else "")
    if not model:
        return {"ok": False, "reason": "no_model", "provider": prov}
    return {"ok": True, "provider": prov, "name": meta["name"], "model": model, "online": meta["online"],
            "caps": capabilities(prov, model, s)}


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
    return {"ok": True, "reply": txt.strip()[:50], "model": llm.model, "caps": llm.caps}


def estimate_tokens(text: str) -> int:
    return int(len(text) / 3.2) + 1

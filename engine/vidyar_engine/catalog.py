"""Catalog of downloadable tools and models with sizes, requirements and licenses."""
from __future__ import annotations

# Sizes are approximate (MB) and are refreshed from the source when possible.
WHISPER_MODELS = [
    {"id": "whisper-tiny", "repo": "Systran/faster-whisper-tiny", "name": "Whisper Tiny", "size_mb": 75,
     "quality": 1, "speed": 5, "req": {"vram_gb": 1, "ram_gb": 2, "gpu_preferred": False},
     "desc": "خیلی سریع، دقت پایین؛ برای فارسی مناسب نیست"},
    {"id": "whisper-base", "repo": "Systran/faster-whisper-base", "name": "Whisper Base", "size_mb": 145,
     "quality": 1, "speed": 5, "req": {"vram_gb": 1, "ram_gb": 2, "gpu_preferred": False},
     "desc": "سریع، دقت کم"},
    {"id": "whisper-small", "repo": "Systran/faster-whisper-small", "name": "Whisper Small", "size_mb": 484,
     "quality": 2, "speed": 4, "req": {"vram_gb": 2, "ram_gb": 4, "gpu_preferred": False},
     "desc": "تعادل خوب برای سیستم‌های ضعیف؛ فارسی متوسط"},
    {"id": "whisper-medium", "repo": "Systran/faster-whisper-medium", "name": "Whisper Medium", "size_mb": 1530,
     "quality": 3, "speed": 3, "req": {"vram_gb": 4, "ram_gb": 8, "gpu_preferred": True},
     "desc": "حداقلِ پیشنهادی برای فارسی"},
    {"id": "whisper-large-v3-turbo", "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "name": "Whisper Large v3 Turbo",
     "size_mb": 1620, "quality": 4, "speed": 4, "req": {"vram_gb": 5, "ram_gb": 8, "gpu_preferred": True},
     "desc": "سریع و دقیق؛ بهترین انتخاب برای بیشتر سیستم‌ها با کارت گرافیک"},
    {"id": "whisper-large-v3", "repo": "Systran/faster-whisper-large-v3", "name": "Whisper Large v3", "size_mb": 3090,
     "quality": 5, "speed": 2, "req": {"vram_gb": 8, "ram_gb": 12, "gpu_preferred": True},
     "desc": "بالاترین دقت؛ مخصوص کارت گرافیک‌های قوی"},
]
for m in WHISPER_MODELS:
    m.update({"kind": "whisper", "license": "MIT", "commercial": True, "category": "subtitle"})


def _gh(repo: str, pattern: str) -> dict:
    return {"type": "github_release", "repo": repo, "pattern": pattern}


TOOLS = [
    {"id": "ffmpeg", "name": "FFmpeg", "kind": "tool", "category": "core", "required": True, "size_mb": 140,
     "license": "GPL-3.0 (separate binary)", "commercial": True,
     "desc": "موتور اصلی پردازش ویدیو و صدا؛ برای همه بخش‌ها لازم است",
     "sources": {
         "win": {"type": "url", "url": "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip", "archive": "zip"},
         "mac": {"type": "multi", "urls": ["https://evermeet.cx/ffmpeg/getrelease/zip", "https://evermeet.cx/ffmpeg/getrelease/ffprobe/zip"], "archive": "zip"},
         "linux": {"type": "url", "url": "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz", "archive": "tar.xz"},
     }},
    {"id": "yt-dlp", "name": "yt-dlp", "kind": "tool", "category": "style", "required": False, "size_mb": 18,
     "license": "Unlicense", "commercial": True,
     "desc": "دانلود ویدیوی نمونه از یوتیوب، آپارات و سایت‌های دیگر",
     "sources": {
         "win": {"type": "url", "url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe", "archive": None, "filename": "yt-dlp.exe"},
         "mac": {"type": "url", "url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos", "archive": None, "filename": "yt-dlp"},
         "linux": {"type": "url", "url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux", "archive": None, "filename": "yt-dlp"},
     }},
    {"id": "deepfilter", "name": "DeepFilterNet (حذف نویز هوشمند)", "kind": "tool", "category": "audio", "required": False,
     "size_mb": 30, "license": "MIT/Apache-2.0", "commercial": True,
     "desc": "حذف نویز با هوش مصنوعی، کیفیت بسیار بهتر از فیلتر معمولی؛ روی CPU هم سریع است",
     "sources": {
         "win": _gh("Rikorose/DeepFilterNet", r"deep-filter-.*x86_64-pc-windows-msvc\.exe$"),
         "mac": _gh("Rikorose/DeepFilterNet", r"deep-filter-.*(aarch64|x86_64)-apple-darwin$"),
         "linux": _gh("Rikorose/DeepFilterNet", r"deep-filter-.*x86_64-unknown-linux-musl$"),
     }},
    {"id": "cuda-libs", "name": "کتابخانه‌های CUDA (شتاب کارت گرافیک)", "kind": "tool", "category": "gpu", "required": False,
     "size_mb": 1150, "license": "NVIDIA EULA", "commercial": True, "nvidia_only": True,
     "desc": "برای اجرای زیرنویس‌گذاری روی کارت گرافیک NVIDIA (تا ۱۰ برابر سریع‌تر)",
     "sources": {
         "win": {"type": "pypi_wheels", "packages": ["nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"], "platform": "win_amd64"},
         "linux": {"type": "pypi_wheels", "packages": ["nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"], "platform": "manylinux"},
     }},
    {"id": "ollama", "name": "Ollama (اجرای مدل‌های هوش مصنوعی لوکال)", "kind": "app", "category": "llm", "required": False,
     "size_mb": 1100, "license": "MIT", "commercial": True,
     "desc": "برنامه‌ای برای اجرای مدل‌های زبانی و بینایی روی کامپیوتر خودتان",
     "sources": {
         "win": {"type": "installer", "url": "https://ollama.com/download/OllamaSetup.exe"},
         "mac": {"type": "page", "url": "https://ollama.com/download/mac"},
         "linux": {"type": "page", "url": "https://ollama.com/download/linux"},
     }},
]

# Local LLMs suggested for Ollama, with requirements. Names are Ollama tags.
OLLAMA_MODELS = [
    {"id": "qwen2.5:3b", "name": "Qwen 2.5 3B", "size_mb": 1900, "vision": False, "req": {"vram_gb": 3, "ram_gb": 8, "gpu_preferred": True},
     "desc": "سبک؛ برای فصل‌بندی و متن یوتیوب"},
    {"id": "qwen2.5:7b", "name": "Qwen 2.5 7B", "size_mb": 4700, "vision": False, "req": {"vram_gb": 6, "ram_gb": 12, "gpu_preferred": True},
     "desc": "خوب برای فارسی و برنامه ادیت"},
    {"id": "qwen2.5:14b", "name": "Qwen 2.5 14B", "size_mb": 9000, "vision": False, "req": {"vram_gb": 11, "ram_gb": 16, "gpu_preferred": True},
     "desc": "دقیق‌تر؛ برای کارت‌های ۱۲ گیگ به بالا"},
    {"id": "gemma3:4b", "name": "Gemma 3 4B (بینایی)", "size_mb": 3300, "vision": True, "req": {"vram_gb": 4, "ram_gb": 8, "gpu_preferred": True},
     "desc": "مدل بینایی سبک؛ تصویر ویدیو را می‌بیند"},
    {"id": "gemma3:12b", "name": "Gemma 3 12B (بینایی)", "size_mb": 8100, "vision": True, "req": {"vram_gb": 10, "ram_gb": 16, "gpu_preferred": True},
     "desc": "مدل بینایی قوی برای ادیت هوشمند و تحلیل ویدیوی نمونه"},
    {"id": "qwen2.5vl:7b", "name": "Qwen 2.5 VL 7B (بینایی)", "size_mb": 6000, "vision": True, "req": {"vram_gb": 8, "ram_gb": 12, "gpu_preferred": True},
     "desc": "بینایی خوب، فهم متن روی صفحه"},
]
for m in OLLAMA_MODELS:
    m.update({"kind": "ollama", "category": "llm", "license": "see model card", "commercial": True})

LLM_PROVIDERS = {
    "openai": {"name": "OpenAI (GPT)", "base_url": "https://api.openai.com/v1", "key": "openai", "compat": "openai",
               "suggested": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini"], "vision": True, "online": True},
    "anthropic": {"name": "Anthropic (Claude)", "base_url": "https://api.anthropic.com/v1", "key": "anthropic", "compat": "anthropic",
                  "suggested": ["claude-sonnet-4-5", "claude-haiku-4-5"], "vision": True, "online": True},
    "gemini": {"name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key": "gemini",
               "compat": "openai", "suggested": ["gemini-2.5-flash", "gemini-2.5-pro"], "vision": True, "online": True},
    "openrouter": {"name": "OpenRouter (همه مدل‌ها)", "base_url": "https://openrouter.ai/api/v1", "key": "openrouter",
                   "compat": "openai", "suggested": ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4.5", "google/gemini-2.5-flash"],
                   "vision": True, "online": True},
    "groq": {"name": "Groq", "base_url": "https://api.groq.com/openai/v1", "key": "groq", "compat": "openai",
             "suggested": ["llama-3.3-70b-versatile"], "vision": False, "online": True},
    "ollama": {"name": "Ollama (لوکال)", "base_url": "http://127.0.0.1:11434/v1", "key": None, "compat": "openai",
               "suggested": ["qwen2.5:7b", "gemma3:12b"], "vision": True, "online": False},
    "lmstudio": {"name": "LM Studio (لوکال)", "base_url": "http://127.0.0.1:1234/v1", "key": None, "compat": "openai",
                 "suggested": [], "vision": True, "online": False},
    "custom": {"name": "سرویس سفارشی (سازگار با OpenAI)", "base_url": "", "key": "custom_llm", "compat": "openai",
               "suggested": [], "vision": True, "online": True},
}

STT_PROVIDERS = {
    "openai": {"name": "OpenAI Whisper", "key": "openai", "models": ["whisper-1"], "word_timestamps": True},
    "groq": {"name": "Groq Whisper (ارزان و سریع)", "key": "groq", "models": ["whisper-large-v3", "whisper-large-v3-turbo"], "word_timestamps": True},
    "elevenlabs": {"name": "ElevenLabs Scribe", "key": "elevenlabs", "models": ["scribe_v1"], "word_timestamps": True},
    "deepgram": {"name": "Deepgram", "key": "deepgram", "models": ["nova-3", "nova-2", "whisper-large"], "word_timestamps": True},
    "assemblyai": {"name": "AssemblyAI", "key": "assemblyai", "models": ["universal", "best", "nano"], "word_timestamps": True},
}


def recommended_whisper(info: dict) -> str:
    vram = info.get("vram_gb", 0)
    if info.get("cuda"):
        if vram >= 8:
            return "whisper-large-v3-turbo"
        if vram >= 4:
            return "whisper-medium"
        return "whisper-small"
    if info.get("apple_silicon"):
        return "whisper-large-v3-turbo" if info.get("ram_gb", 0) >= 16 else "whisper-small"
    if info.get("ram_gb", 0) >= 16 and info.get("threads", 4) >= 12:
        return "whisper-small"
    return "whisper-small"

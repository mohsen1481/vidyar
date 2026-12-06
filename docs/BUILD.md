<div dir="rtl">

# ساخت، توسعه و انتشار ویدیار

## معماری

```
┌──────────────── Tauri (Rust) ───────────────┐
│  پنجره برنامه + رابط React (فارسی، RTL)     │
│  هنگام اجرا، موتور را روی پورت محلی با      │
│  توکن تصادفی اجرا و هنگام خروج متوقف می‌کند │
└───────────────┬─────────────────────────────┘
                │ HTTP + SSE (127.0.0.1 فقط)
┌───────────────▼─────────────────────────────┐
│ موتور Python (FastAPI) — vidyar-engine.exe  │
│ کات، سینک، Whisper، VAD، رندر FFmpeg، LLM،  │
│ ریلز، تحلیل سبک، مدیر دانلود مدل‌ها          │
└─────────────────────────────────────────────┘
```

- همه ادیت‌ها در `project.json` ذخیره می‌شوند (غیرمخرب). رندر فقط موقع خروجی انجام می‌شود.
- همه زمان‌ها بر اساس زمان فایل اصلی (master) هستند؛ به همین دلیل خاموش/روشن کردن کات‌ها زیرنویس، زوم و متن‌ها را خراب نمی‌کند.
- داده‌های برنامه: ویندوز `%LOCALAPPDATA%\Vidyar`، مک `~/Library/Application Support/Vidyar`.

## اجرای نسخه توسعه

پیش‌نیازها: Python 3.11، Node.js 20، Rust (از rustup.rs)، و روی ویندوز «Microsoft C++ Build Tools».

```bash
# ۱) موتور
cd engine
python -m venv .venv
.venv\Scripts\activate        # مک/لینوکس: source .venv/bin/activate
pip install -r requirements-dev.txt

# ۲) رابط کاربری + پوسته
cd ../app
npm install
npm run tauri dev             # موتور خودکار با python ../../engine/run_engine.py اجرا می‌شود
```

برای اجرای رابط در مرورگر (بدون Rust):

```bash
cd engine && python run_engine.py --port 8765 --token dev
cd app && npm run dev          # http://127.0.0.1:5173
```

### متن فارسی روی ویندوز در حالت توسعه
Pillow برای نوشتن درست فارسی (Raqm) به کتابخانه FriBiDi نیاز دارد. در نصب‌کننده نهایی این فایل خودکار قرار می‌گیرد. برای اجرای توسعه روی ویندوز، `libfribidi-0.dll` را (مثلاً از MSYS2: `pacman -S mingw-w64-x86_64-fribidi`) در پوشه `engine/vidyar_engine/native/` بگذارید. وضعیت در «تنظیمات › ابزارها و مدل‌ها» نمایش داده می‌شود.

## ابزارهایی که ادیت با آن‌ها انجام می‌شود
| کار | ابزار |
|---|---|
| خواندن، برش، استخراج صدا، میکس، خروجی H.264/AAC، چسباندن تکه‌ها | FFmpeg / FFprobe |
| سینک دو فایل با صدای مشترک، اصلاح دریفت، تحلیل سکوت، ترکیب تصویر | NumPy |
| پیدا کردن و دنبال کردن صورت، زوم، کراپ، چرخش زنگوله | OpenCV (YuNet) |
| متن فارسی (اتصال حروف و راست‌به‌چپ)، قاب‌ها و سایه‌ها | Pillow + Raqm |
| متن گفتار با زمان دقیق هر کلمه | faster-whisper (پیش‌فرض: small) |
| صدا | `highpass` → `afftdn` → `acompressor` → `loudnorm` (دو مرحله، ‎-14 LUFS) → `alimiter`؛ موسیقی و زنگوله با `amix` و `adelay`؛ اندازه‌گیری با `ebur128` و `astats` |
| فونت | Vazirmatn (Black، ExtraBold، Bold، Medium)، Lalezar |
| موشن گرافیک و نکته‌ها | Pillow + NumPy + OpenCV، فریم‌به‌فریم با کد، کدگذاری با FFmpeg؛ آیکون‌ها: Material Icons (Apache-2.0) |
| کارگردان هوشمند | `director.py`: چند درخواست کوچک JSON به هوش مصنوعی (طرح کلی، موشن گرافیک، زوم و نکته‌ها، کادر زوم با مدل بینایی) + اعتبارسنجی + روش جایگزین بدون هوش مصنوعی. Ollama با API بومی و پنجره متن بزرگ‌تر |
| تصمیم کات با هوش مصنوعی | `cutreview.py`: متن با شماره کلمه‌ها به مدل داده می‌شود؛ بازه‌های حذف اعتبارسنجی می‌شوند (سقف حذف، حذف «تنها نسخه» ممنوع) |
| سینک | `sync.py`: اختلاف کلی + دریفت + نقشه بخش‌به‌بخش (هر ۲۰ ثانیه، پله‌ها با دوبخشی دقیق می‌شوند)؛ `render.face_select`: فریم‌های دوربین برای هر تکه جداگانه انتخاب می‌شوند تا خطا جمع نشود؛ `avsync.py`: حرکت دهان در برابر صدا |
| حلقه بازبینی | `review.py`: پیش‌نمایش 540p ← بررسی لبه‌ها، Whisper، گوش و چشم هوش مصنوعی ← اصلاح ← تا ۳ دور ← خروجی نهایی |
| بررسی کیفیت | Whisper + تحلیل سیگنال (همیشه)، و اگر وصل باشد هوش مصنوعی صوتی/تصویری (Gemini یا هر API سازگار با OpenAI، یا مدل لوکال) |

## تست‌ها

```bash
cd engine
python tests/make_media.py ../testmedia          # ویدیوی آزمایشی (اسکرین + دوربین با اختلاف زمانی)
VIDYAR_TEST_MEDIA=../testmedia python -m pytest -q tests
```

## ساخت نصب‌کننده ویندوز (exe)

### روش آسان: GitHub Actions (پیشنهادی)
1. کد را در یک مخزن GitHub بگذارید.
2. در `engine/vidyar_engine/__init__.py` مقدار `GITHUB_REPO` را به `نام‌کاربری/نام‌مخزن` خودتان تغییر دهید (برای بررسی به‌روزرسانی).
3. یک تگ بسازید و push کنید:
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```
4. بعد از حدود ۲۰ دقیقه، فایل `Vidyar_0.1.0_x64-setup.exe` در بخش Releases (به‌صورت پیش‌نویس) و در Artifacts همان اجرا آماده است. از تب Actions هم می‌توانید دستی «Run workflow» بزنید.

### روش دستی روی ویندوز
```powershell
cd engine
pip install -r requirements.txt pyinstaller
pyinstaller vidyar-engine.spec --noconfirm
Copy-Item -Recurse dist\vidyar-engine\* ..\app\src-tauri\engine-bin\
cd ..\app
npm ci
npx tauri build --bundles nsis
# خروجی: app\src-tauri\target\release\bundle\nsis\Vidyar_0.1.0_x64-setup.exe
```

### امضای کد (اختیاری ولی مهم برای انتشار عمومی)
بدون امضا، ویندوز هنگام نصب هشدار SmartScreen نشان می‌دهد («More info › Run anyway»). برای حذف هشدار یک گواهی Code Signing بگیرید و طبق مستندات Tauri (`bundle.windows.certificateThumbprint` یا `signCommand`) تنظیم کنید.

## نسخه مک
Workflow یک نسخه بدون امضا (`.dmg`) هم می‌سازد. برای انتشار عمومی، حساب Apple Developer و تنظیم Notarization لازم است (متغیرهای `APPLE_CERTIFICATE`، `APPLE_ID`، … در Tauri). روی مک، Whisper روی CPU اجرا می‌شود؛ پشتیبانی از MLX در نسخه‌های بعدی اضافه می‌شود.

## افزودن زبان جدید رابط
متن‌های فارسی کلید ترجمه هستند. اجرا کنید:
```bash
cd app && node scripts/extract-i18n.mjs
```
همه متن‌ها در `app/src/locales/en.json` اضافه می‌شوند؛ مقدار هر کلید را ترجمه کنید.

## بخش‌های پولی در آینده
`engine/vidyar_engine/features.py` نقطه واحد بررسی قابلیت‌هاست. نسخه متن‌باز همه‌چیز را رایگان دارد. بخش‌های پولی را به‌صورت ماژول یا سرویس جداگانه (خارج از این مخزن) پیاده کنید و با `register_provider` ثبت کنید.

## مدل‌ها و ابزارهایی که برنامه دانلود می‌کند (با اجازه کاربر)
| مورد | منبع | مجوز |
|---|---|---|
| FFmpeg | BtbN/FFmpeg-Builds (ویندوز)، evermeet.cx (مک) | GPL |
| Whisper (faster-whisper) | HuggingFace: Systran/* و mobiuslabsgmbh/* | MIT |
| CUDA (cuBLAS/cuDNN) | PyPI: nvidia-cublas-cu12، nvidia-cudnn-cu12 | NVIDIA EULA |
| yt-dlp | GitHub yt-dlp | Unlicense |
| مدل‌های Ollama | ollama.com | طبق کارت هر مدل |

مدل‌های کوچک Silero VAD و YuNet (تشخیص چهره) داخل برنامه هستند (MIT).

</div>

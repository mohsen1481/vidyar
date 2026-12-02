"""Subtitles: cue building from word timestamps, Persian-correct ASS rendering, SRT/VTT export."""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from .cutter import TimeMap
from .persian import is_persian, normalize, rtl_line

SENT_END = (".", "؟", "?", "!", "…")
SOFT_BREAK = ("،", ",", "؛", ";", ":")


def build_cues(words: list[dict], max_chars: int = 42, max_lines: int = 2, max_dur: float = 5.5,
               gap_break: float = 0.7, min_dur: float = 0.8) -> list[dict]:
    limit = max_chars * max_lines
    cues: list[dict] = []
    cur: list[dict] = []

    def flush():
        if not cur:
            return
        text = normalize(" ".join(w["w"] for w in cur))
        cues.append({"id": uuid.uuid4().hex[:8], "s": cur[0]["s"], "e": cur[-1]["e"], "text": text,
                     "words": [{"w": w["w"], "s": w["s"], "e": w["e"]} for w in cur], "edited": False})
        cur.clear()

    for w in words:
        if cur:
            length = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            dur = w["e"] - cur[0]["s"]
            gap = w["s"] - cur[-1]["e"]
            if length > limit or dur > max_dur or gap > gap_break:
                flush()
            elif cur[-1]["w"].endswith(SENT_END) and length > max_chars * 0.5:
                flush()
            elif cur[-1]["w"].endswith(SOFT_BREAK) and length > max_chars * 1.2:
                flush()
        cur.append(w)
    flush()
    # extend very short cues into following silence
    for i, c in enumerate(cues):
        nxt = cues[i + 1]["s"] if i + 1 < len(cues) else c["e"] + 2
        if c["e"] - c["s"] < min_dur:
            c["e"] = min(nxt - 0.05, c["s"] + min_dur)
    return cues


def wrap_lines(text: str, max_chars: int, max_lines: int) -> list[str]:
    words = text.split()
    if len(text) <= max_chars or max_lines == 1:
        return [text]
    # balanced split into two lines
    best, best_score = [text], 1e9
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = abs(len(a) - len(b)) + (0 if len(a) <= max_chars and len(b) <= max_chars else 100)
        if score < best_score:
            best, best_score = [a, b], score
    return best[:max_lines]


def cues_to_output(cues: list[dict], tm: TimeMap) -> list[dict]:
    """Re-time cues to the cut output timeline, dropping removed words."""
    out = []
    for c in cues:
        if c.get("edited") or not c.get("words"):
            rs = tm.range_to_out(c["s"], c["e"])
            if not rs:
                continue
            out.append({"s": rs[0][0], "e": rs[-1][1], "text": c["text"], "words": []})
            continue
        kept = []
        for w in c["words"]:
            mid = (w["s"] + w["e"]) / 2
            o = tm.to_out(mid)
            if o is None:
                continue
            kept.append({"w": w["w"], "s": tm.to_out_clamped(w["s"]), "e": tm.to_out_clamped(w["e"])})
        if not kept:
            continue
        out.append({"s": kept[0]["s"], "e": kept[-1]["e"], "text": normalize(" ".join(w["w"] for w in kept)), "words": kept})
    for i in range(len(out) - 1):
        if out[i]["e"] > out[i + 1]["s"]:
            out[i]["e"] = out[i + 1]["s"] - 0.01
        elif out[i + 1]["s"] - out[i]["e"] < 0.25:
            out[i]["e"] = out[i + 1]["s"] - 0.01  # avoid flicker between close cues
    return [c for c in out if c["e"] - c["s"] > 0.1]


def _ts_srt(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(int(round(t * 1000)), 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues: list[dict], max_chars: int = 42, max_lines: int = 2) -> str:
    lines = []
    for i, c in enumerate(cues, 1):
        txt = "\n".join(rtl_line(x) for x in wrap_lines(c["text"], max_chars, max_lines))
        lines.append(f"{i}\n{_ts_srt(c['s'])} --> {_ts_srt(c['e'])}\n{txt}\n")
    return "\n".join(lines)


def to_vtt(cues: list[dict], max_chars: int = 42, max_lines: int = 2) -> str:
    out = ["WEBVTT", ""]
    for c in cues:
        txt = "\n".join(wrap_lines(c["text"], max_chars, max_lines))
        out.append(f"{_ts_srt(c['s']).replace(',', '.')} --> {_ts_srt(c['e']).replace(',', '.')}")
        out.append(txt)
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- ASS

def ass_color(hex_color: str, default: str = "&H00FFFFFF") -> str:
    h = (hex_color or "").lstrip("#")
    if len(h) not in (6, 8):
        return default
    r, g, b = h[0:2], h[2:4], h[4:6]
    a = h[6:8] if len(h) == 8 else "FF"
    alpha = 255 - int(a, 16)
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts_ass(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{c:02d}"


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", "\\N")


class AssDoc:
    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.styles: list[str] = []
        self.events: list[str] = []

    def style(self, name: str, font: str, size: int, color: str = "#FFFFFF", outline_color: str = "#000000",
              outline: float = 3, shadow: float = 1, back: str = "#00000080", box: bool = False, align: int = 2,
              margin_v: int = 60, margin_lr: int = 60, bold: bool = False, rtl: bool = True) -> None:
        border_style = 3 if box else 1
        enc = -1 if rtl else 1
        self.styles.append(
            f"Style: {name},{font},{size},{ass_color(color)},{ass_color(color)},{ass_color(outline_color)},{ass_color(back, '&H80000000')},"
            f"{-1 if bold else 0},0,0,0,100,100,0,0,{border_style},{outline},{shadow},{align},{margin_lr},{margin_lr},{margin_v},{enc}")

    def event(self, s: float, e: float, style: str, text: str, layer: int = 0, raw: bool = False) -> None:
        body = text if raw else _esc(text)
        self.events.append(f"Dialogue: {layer},{_ts_ass(s)},{_ts_ass(e)},{style},,0,0,0,,{body}")

    def render(self) -> str:
        head = [
            "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {self.w}", f"PlayResY: {self.h}",
            "WrapStyle: 2", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            *self.styles, "", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            *self.events, "",
        ]
        return "\n".join(head)

    def save(self, path: Path) -> Path:
        path.write_text(self.render(), "utf-8-sig")
        return path


ALIGN = {"bottom": 2, "middle": 5, "top": 8}


def add_subtitles(doc: AssDoc, cues: list[dict], style: dict, scale: float = 1.0, pos: tuple[int, int] | None = None,
                  style_name: str = "Sub") -> None:
    size = int(style.get("size", 58) * scale)
    doc.style(style_name, style.get("font", "Vazirmatn"), size, style.get("color", "#FFFFFF"), style.get("outline_color", "#000000"),
              style.get("outline", 3) * scale, style.get("shadow", 1) * scale, style.get("box_color", "#000000AA"),
              bool(style.get("box")), 5 if pos else ALIGN.get(style.get("position", "bottom"), 2),
              int(style.get("margin_v", 70) * scale), int(60 * scale), bold=bool(style.get("bold", False)))
    max_chars = int(style.get("max_chars", 42))
    max_lines = int(style.get("max_lines", 2))
    karaoke = bool(style.get("karaoke")) and any(c.get("words") for c in cues)
    hl = ass_color(style.get("highlight", "#FFD400"))
    prefix = f"{{\\an5\\pos({pos[0]},{pos[1]})}}" if pos else ""
    for c in cues:
        lines = wrap_lines(c["text"], max_chars, max_lines)
        if not karaoke or not c.get("words"):
            doc.event(c["s"], c["e"], style_name, prefix + "\\N".join(_esc(rtl_line(x)) for x in lines), raw=True)
            continue
        # one event per word: the active word is highlighted (works for RTL, unlike \k sweeps)
        words = c["words"]
        tokens = c["text"].split()
        if len(tokens) != len(words):
            tokens = [w["w"] for w in words]
        breaks = set()
        acc = 0
        for line in lines[:-1]:
            acc += len(line.split())
            breaks.add(acc)
        for i, w in enumerate(words):
            s = w["s"] if i else c["s"]
            e = words[i + 1]["s"] if i + 1 < len(words) else c["e"]
            if e <= s:
                continue
            parts = []
            for j, tok in enumerate(tokens):
                if j in breaks:
                    parts.append("\\N")
                t = _esc(tok)
                parts.append(f"{{\\c{hl}}}{t}{{\\r}}" if j == i else t)
            body = ""
            for p_ in parts:
                body += p_ if p_ == "\\N" else (p_ if body.endswith("\\N") or not body else " " + p_)
            rl = "\u200f" if is_persian(c["text"]) else ""
            doc.event(s, e, style_name, prefix + rl + body + rl, raw=True)


def add_text_overlay(doc: AssDoc, ov: dict, s: float, e: float, brand: dict, scale: float = 1.0) -> None:
    """Text overlays (titles, lower thirds, callouts) rendered through libass so Persian shapes correctly."""
    kind = ov.get("type", "text")
    colors = brand.get("colors", {})
    name = f"ov_{ov.get('id', uuid.uuid4().hex[:6])}"
    font = ov.get("font") or (brand.get("title_font") or "Lalezar")
    size = int((ov.get("size") or (64 if kind == "text" else 48)) * scale)
    color = ov.get("color") or colors.get("primary", "#FFD400")
    box = bool(ov.get("box", kind == "lower_third"))
    back = ov.get("box_color") or (colors.get("bg", "#24103F") + "E6")
    doc.style(name, font, size, color, ov.get("outline_color", "#000000"), 0 if box else 3 * scale, 0, back, box, 5, 0, 0, bold=False)
    x = int(float(ov.get("x", 0.5)) * doc.w)
    y = int(float(ov.get("y", 0.12 if kind == "text" else 0.82)) * doc.h)
    fade = "{\\fad(250,250)}"
    text = "\\N".join(_esc(rtl_line(t)) for t in str(ov.get("text", "")).split("\n"))
    doc.event(s, e, name, f"{{\\an5\\pos({x},{y})}}{fade}{text}", layer=5, raw=True)


def clean_cue_text(text: str) -> str:
    return re.sub(r"\s+", " ", normalize(text)).strip()

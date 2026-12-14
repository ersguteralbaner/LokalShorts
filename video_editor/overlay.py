"""Hook text overlay: a big bold title in the top third for the first few
seconds — the classic Shorts retention hook ("She did WHAT at the gym").

Implemented as an extra ASS style + event merged into the clip's caption
file (or a standalone ASS file when captions are off), so it burns through
the exact same subtitles plumbing as captions: correct at final resolution,
system fonts via libass, no drawtext/fontconfig headaches on Windows.
"""

from pathlib import Path
import math
import re


FONTS = ("Arial", "Arial Black", "Impact", "Verdana", "Tahoma", "Trebuchet MS", "Segoe UI", "Georgia", "Comic Sans MS", "Courier New")


def shorts_preset():
    return {"font":"Arial", "font_size":54, "color":"#000000", "background":"rounded",
            "background_color":"#FFFFFF", "background_opacity":1, "background_radius":12,
            "background_padding":8, "max_width":.76, "bold":True, "italic":False, "shadow":False,
            "outline":0, "align":"center", "x":.5, "y":.13}


def clean_hook(h):
    """Keep backwards-compatible old hooks and validate all new style values."""
    def number(key, default, low, high):
        try:
            n = float(h.get(key, default))
            return max(low, min(high, n)) if math.isfinite(n) else default
        except (ValueError, TypeError):
            return default
    def color(key, default):
        value = h.get(key, default)
        return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default
    out = {"text": str(h.get("text", "")).strip()[:120], "seconds": number("seconds", 3, 0.1, 86400)}
    if h.get("placement") in ("manual", "auto"):
        out["placement"] = h["placement"]
    if "x" in h or "y" in h:
        out.update(x=number("x", .5, .03, .97), y=number("y", .13, .03, .97))
    if "font" in h:
        out["font"] = h["font"] if h["font"] in FONTS else "Arial Black"
    for key, default, low, high in (("font_size",96,24,200), ("background_opacity",.85,0,1), ("outline",9,0,16), ("background_radius",18,0,60), ("background_padding",22,4,50), ("max_width",.88,.35,.98)):
        if key in h:
            out[key] = number(key, default, low, high)
    for key, default in (("color","#FFFFFF"),("background_color","#000000"),("outline_color","#000000")):
        if key in h:
            out[key] = color(key, default)
    for key, values, default in (("background", ("none","box","rounded"),"none"),("align", ("left","center","right"),"center")):
        if key in h:
            out[key] = h[key] if h[key] in values else default
    for key, default in (("bold",True),("italic",False),("shadow",True)):
        if key in h:
            out[key] = bool(h.get(key, default))
    return out


def _ass_color(color, opacity=1):
    r,g,b = color[1:3],color[3:5],color[5:7]
    return f"&H{round((1-opacity)*255):02X}{b}{g}{r}".upper()


def _hook_style(canvas: tuple[int, int], font: str = "Arial Black", hook=None) -> str:
    h = clean_hook(hook or {})
    scale = canvas[1] / 1920
    size = round(h.get("font_size",96) * scale)
    primary = _ass_color(h.get("color", "#FFFFFF"))
    box = h.get("background") == "box"
    bg = _ass_color(h.get("background_color", "#000000"), h.get("background_opacity", .85))
    outline = bg if box else _ass_color(h.get("outline_color", "#000000"))
    shadow = 0 if box or not h.get("shadow",True) else max(1, round(3 * scale))
    border = round((8 if box else 0 if h.get("background") == "rounded" else h.get("outline",9)) * scale, 2)
    if h.get("background") == "rounded":
        shadow = 0
    align = {"left":4,"center":5,"right":6}[h.get("align","center")] if "x" in h or h.get("background") == "rounded" else 8
    return (f"Style: Hook,{h.get('font',font)},{size},{primary},{primary},{outline},"
            f"{bg if box else '&H7F000000'},{-1 if h.get('bold',True) else 0},"
            f"{-1 if h.get('italic',False) else 0},0,0,100,100,0,0,{3 if box else 1},"
            f"{border},{shadow},{align},60,60,{round(190*scale)},1")


_MINIMAL_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ass_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _sanitize_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "").replace("}", "").replace("\r", "").strip()


def _hook_event(text: str, seconds: float, hook=None, canvas=(1080,1920), layer: int = 1,
                *, wrap: bool = True) -> str:
    clean = _sanitize_text(text).replace("\n", r"\N")
    h = clean_hook(hook or {})
    if "x" in h:
        clean = r"{\pos(%d,%d)}" % (round(h["x"]*canvas[0]), round(h["y"]*canvas[1])) + clean
    if not wrap:
        clean = r"{\q2}" + clean
    return f"Dialogue: {layer},{_ass_time(0)},{_ass_time(seconds)},Hook,,0,0,0,,{clean}"


def _hook_text_layout(hook, canvas, font):
    import os
    import subprocess
    from PIL import ImageFont
    h = clean_hook(hook)
    w, height = canvas
    scale = height / 1920
    size = max(1, round(h.get("font_size",96)*scale))
    name = h.get("font", font)
    win_names = {"Arial":"arial", "Arial Black":"ariblk", "Verdana":"verdana", "Tahoma":"tahoma",
                 "Segoe UI":"segoeui", "Georgia":"georgia", "Impact":"impact", "Trebuchet MS":"trebuc",
                 "Comic Sans MS":"comic", "Courier New":"cour"}
    path = None
    if os.name == 'nt':
        root = Path(os.environ.get('WINDIR','C:/Windows')) / 'Fonts'
        stem = win_names.get(name,'arial')
        suffix = {'arial':('bd','bi','i'), 'verdana':('b','z','i'), 'segoeui':('b','z','i'),
                  'tahoma':('bd','bd',''), 'georgia':('b','z','i'), 'trebuc':('bd','bi','it'),
                  'comic':('bd','z','i'),'cour':('bd','bi','i')}.get(stem, ('','',''))
        variant = suffix[1 if h.get('italic') and h.get('bold',True) else 0 if h.get('bold',True) else 2] if h.get('bold',True) or h.get('italic') else ''
        for p in (root/(stem+variant+'.ttf'), root/(stem+'.ttf'), root/'arialbd.ttf'):
            if p.exists(): path=str(p);break
    else:
        try:
            style = ('Bold ' if h.get('bold',True) else '') + ('Italic' if h.get('italic') else '')
            path = subprocess.check_output(['fc-match','-f','%{file}',f'{name}:style={style.strip() or "Regular"}'],text=True,timeout=3).strip()
        except (OSError,subprocess.SubprocessError):
            pass
    try:
        f = ImageFont.truetype(path or 'DejaVuSans-Bold.ttf',size)
    except OSError:
        f = ImageFont.load_default(size=size)
    background = h.get("background")
    pad = (h.get('background_padding',22) if background == "rounded"
           else 8 if background == "box" else h.get("outline",9))*scale
    max_width = h.get("max_width", .88)
    limit = max(1,w*max_width-2*pad-size*.12)
    text = _sanitize_text(h["text"])
    lines=[]
    for paragraph in text.split('\n'):
        line=''
        for word in paragraph.split():
            trial=(line+' '+word).strip()
            if line and f.getlength(trial)>limit:
                lines.append(line);line=word
            else: line=trial
        lines.append(line)
    widths = [f.getlength(line) for line in lines] or [0]
    block_w = min(w * .98, max(widths, default=0) + 2 * pad + size * .12)
    return h, size, pad, lines, widths, block_w


def hook_preview_layout(hook, canvas):
    _, _, _, lines, _, width = _hook_text_layout(hook, canvas, "Arial Black")
    return {"lines": lines, "width": width / canvas[0]}


def _rounded_events(hook, canvas, font):
    h, size, pad, lines, widths, block_w = _hook_text_layout(hook, canvas, font)
    w, height = canvas
    scale = height / 1920
    text_h = size * 1.05
    gap = max(2 * scale, size * 0.12)
    line_box_h = text_h + 2 * pad
    block_h = len(lines) * line_box_h + max(0, len(lines) - 1) * gap
    x = h.get('x', .5) * w
    y = h.get('y', .13) * height
    align = h.get('align', 'center')
    left = x if align == 'left' else x - block_w if align == 'right' else x - block_w / 2
    left = max(0, min(w - block_w, left))
    top = max(0, min(height - block_h, y - block_h / 2))

    r0 = h.get('background_radius', 18) * scale
    k = .55228475
    def pt(*args): return ' '.join(str(round(a)) for a in args)
    def rounded_rect(l, t, r, b):
        rr = min(r0, (r-l)/2, (b-t)/2)
        c = rr * k
        return (
            'm ' + pt(l + rr, t) + ' l ' + pt(r - rr, t) +
            ' b ' + pt(r - rr + c, t, r, t + rr - c, r, t + rr) +
            ' l ' + pt(r, b - rr) +
            ' b ' + pt(r, b - rr + c, r - rr + c, b, r - rr, b) +
            ' l ' + pt(l + rr, b) +
            ' b ' + pt(l + rr - c, b, l, b - rr + c, l, b - rr) +
            ' l ' + pt(l, t + rr) +
            ' b ' + pt(l, t + rr - c, l + rr - c, t, l + rr, t)
        )

    col = _ass_color(h.get('background_color', '#000000'), h.get('background_opacity', .85))
    alpha = col[2:4]
    rgb = col[4:10]
    bg_tag = r'{\an7\pos(0,0)\bord0\shad0\1c&H' + rgb + r'&\1a&H' + alpha + r'&\p1}'
    events = []
    for i, line in enumerate(lines):
        line_text_w = widths[i] if i < len(widths) else 0
        line_w = min(block_w, line_text_w + 2 * pad + size * .12)
        line_left = left if align == 'left' else (left + block_w - line_w if align == 'right' else left + (block_w - line_w) / 2)
        line_top = top + i * (line_box_h + gap)
        line_right = line_left + line_w
        line_bottom = line_top + line_box_h
        drawing = rounded_rect(line_left, line_top, line_right, line_bottom)
        events.append(f'Dialogue: {1+i},{_ass_time(0)},{_ass_time(h["seconds"])},Hook,,0,0,0,,{bg_tag}{drawing}' + r'{\p0}')
        tx = line_left + pad if align == 'left' else line_right - pad if align == 'right' else (line_left + line_right) / 2
        ty = (line_top + line_bottom) / 2
        pos = {**h, 'x': tx / w, 'y': ty / height}
        events.append(_hook_event(line, h['seconds'], pos, canvas, layer=100+i, wrap=False))
    return '\n'.join(events)


def ensure_hook(
    ass_path: Path | None,
    target: Path,
    hook: dict,
    canvas: tuple[int, int] = (1080, 1920),
    font: str = "Arial Black",
) -> Path:
    """Merge the hook title into the clip's ASS file. If a captions file
    exists, the Hook style + event are added to it; otherwise a minimal ASS
    with only the hook is written to `target`. Returns the file to burn.
    font: override for non-Latin content (see video.captions.SCRIPT_FONTS)."""
    text, seconds = hook["text"], float(hook["seconds"])
    style = _hook_style(canvas, font, hook)
    if hook.get("background") == "rounded":
        event = _rounded_events(hook, canvas, font)
    elif "max_width" in hook:
        h, _, _, lines, _, block_width = _hook_text_layout(hook, canvas, font)
        if "x" in h:
            anchor = {"left":0,"center":.5,"right":1}[h.get("align","center")]
            width = block_width/canvas[0]
            h["x"] = min(1-(1-anchor)*width, max(anchor*width, h["x"]))
        event = _hook_event("\n".join(lines), seconds, h, canvas, wrap=False)
    else:
        event = _hook_event(text, seconds, hook, canvas)
    if ass_path is not None and ass_path.exists():
        content = ass_path.read_text(encoding="utf-8")
        # Style goes right before the [Events] section; event goes at the end.
        content = content.replace("\n[Events]", f"\n{style}\n\n[Events]", 1)
        content = content.rstrip("\n") + "\n" + event + "\n"
        ass_path.write_text(content, encoding="utf-8")
        return ass_path
    target.write_text(
        _MINIMAL_HEADER.format(w=canvas[0], h=canvas[1], style=style)
        + event
        + "\n",
        encoding="utf-8",
    )
    return target

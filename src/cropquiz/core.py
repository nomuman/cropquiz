"""cropquiz core: turn your own photos into a single-file reveal quiz.

Zero dependencies, no network. Photos are embedded in one HTML file after
their metadata (EXIF location, PNG text, WebP EXIF/XMP) is stripped, so a
family photo can be shared as a game without sharing where it was taken.
"""

from __future__ import annotations

import base64
import html
import json
import random
import struct
import unicodedata
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

MODES = ("tiles", "blur", "zoom", "mixed")
STEPS = 8
_PUNCT = set(" \t\r\n-_・、。,.!！?？'\"「」『』()（）")


def normalize_answer(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return "".join(ch for ch in text if ch not in _PUNCT)


def answer_hash(text: str) -> str:
    """FNV-1a over UTF-8. The generated page uses the same function.

    This only keeps the answer out of plain sight in the page source.
    It is a game, not a secret.
    """
    h = 0x811C9DC5
    for byte in normalize_answer(text).encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def _encode_answer(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")[::-1]


# ---------------------------------------------------------------- images

@dataclass
class ImageInfo:
    kind: str  # jpeg | png | gif | webp | svg
    mime: str
    width: int | None
    height: int | None
    metadata: list[str] = field(default_factory=list)


def sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "svg"
    return None


_MIME = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "svg": "image/svg+xml",
}


def _jpeg_segments(data: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield (marker, segment_bytes_including_marker) until SOS, then rest."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        if marker == 0xDA:  # start of scan: image data follows
            yield marker, data[i:]
            return
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        yield marker, data[i : i + 2 + length]
        i += 2 + length


def _strip_jpeg(data: bytes) -> tuple[bytes, list[str]]:
    removed: list[str] = []
    out = bytearray(data[:2])
    for marker, seg in _jpeg_segments(data):
        # APP1 (EXIF/XMP), APP2 (ICC/FlashPix), APP13 (Photoshop), COM
        if marker in (0xE1, 0xE2, 0xED, 0xFE):
            name = {0xE1: "EXIF/XMP", 0xE2: "APP2", 0xED: "APP13", 0xFE: "comment"}
            removed.append(name[marker])
            continue
        out += seg
        if marker == 0xDA:
            break
    return bytes(out), removed


def _strip_png(data: bytes) -> tuple[bytes, list[str]]:
    removed: list[str] = []
    out = bytearray(data[:8])
    i = 8
    drop = {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"}
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i : i + 4])[0]
        ctype = data[i + 4 : i + 8]
        chunk = data[i : i + 12 + length]
        if ctype in drop:
            removed.append(ctype.decode("ascii"))
        else:
            out += chunk
        i += 12 + length
        if ctype == b"IEND":
            break
    return bytes(out), removed


def _strip_webp(data: bytes) -> tuple[bytes, list[str]]:
    removed: list[str] = []
    body = bytearray(data[12:])
    out_chunks = bytearray()
    i = 0
    while i + 8 <= len(body):
        ctype = bytes(body[i : i + 4])
        length = struct.unpack("<I", body[i + 4 : i + 8])[0]
        padded = length + (length % 2)
        chunk = body[i : i + 8 + padded]
        if ctype in (b"EXIF", b"XMP "):
            removed.append(ctype.decode("ascii").strip())
        else:
            # VP8X feature flags: clear EXIF (0x08) and XMP (0x04) bits
            if ctype == b"VP8X" and length >= 1:
                chunk = bytearray(chunk)
                chunk[8] &= ~0x0C
                chunk = bytes(chunk)  # type: ignore[assignment]
            out_chunks += chunk
        i += 8 + padded
    riff_size = 4 + len(out_chunks)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + bytes(out_chunks), removed


def strip_metadata(data: bytes, kind: str) -> tuple[bytes, list[str]]:
    if kind == "jpeg":
        return _strip_jpeg(data)
    if kind == "png":
        return _strip_png(data)
    if kind == "webp":
        return _strip_webp(data)
    return data, []


def dimensions(data: bytes, kind: str) -> tuple[int | None, int | None]:
    try:
        if kind == "png" and len(data) >= 24:
            return struct.unpack(">II", data[16:24])
        if kind == "gif" and len(data) >= 10:
            return struct.unpack("<HH", data[6:10])
        if kind == "jpeg":
            for marker, seg in _jpeg_segments(data):
                if marker in (0xC0, 0xC1, 0xC2) and len(seg) >= 9:
                    height, width = struct.unpack(">HH", seg[5:9])
                    return width, height
        if kind == "webp" and data[12:16] == b"VP8X" and len(data) >= 30:
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return width, height
    except (struct.error, IndexError):
        pass
    return None, None


def jpeg_orientation(data: bytes) -> int:
    """EXIF orientation (1-8), or 1 when absent. Stripping EXIF removes
    the flag, so a rotated phone photo needs transposing first."""
    for marker, seg in _jpeg_segments(data):
        if marker != 0xE1 or not seg[4:].startswith(b"Exif\x00\x00"):
            continue
        tiff = seg[10:]
        try:
            endian = "<" if tiff[:2] == b"II" else ">"
            ifd = struct.unpack(endian + "I", tiff[4:8])[0]
            count = struct.unpack(endian + "H", tiff[ifd:ifd + 2])[0]
            for n in range(count):
                entry = tiff[ifd + 2 + n * 12: ifd + 14 + n * 12]
                tag, _type, _num = struct.unpack(endian + "HHI", entry[:8])
                if tag == 0x0112:
                    value: int = struct.unpack(endian + "H", entry[8:10])[0]
                    return value
        except (struct.error, IndexError):
            return 1
    return 1


def inspect_image(data: bytes) -> ImageInfo:
    kind = sniff(data)
    if kind is None:
        raise ValueError("not a JPEG, PNG, GIF, WebP, or SVG image")
    _, metadata = strip_metadata(data, kind)
    width, height = dimensions(data, kind)
    return ImageInfo(kind, _MIME[kind], width, height, metadata)


def maybe_resize(data: bytes, kind: str, width: int | None) -> bytes:
    """Resize with Pillow when asked. Pillow is optional, never required."""
    if not width:
        return data
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(
            "--width needs Pillow (pip install Pillow); "
            "without it the photo is embedded as-is"
        ) from exc
    import io

    from PIL import ImageOps

    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)))
    buf = io.BytesIO()
    fmt = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}.get(kind, "PNG")
    img.convert("RGB").save(buf, fmt, quality=85)
    return buf.getvalue()


# ---------------------------------------------------------------- quiz

@dataclass
class Question:
    image_data: bytes
    kind: str
    answer: str
    aliases: list[str] = field(default_factory=list)
    hint: str = ""
    choices: list[str] = field(default_factory=list)
    mode: str = "mixed"
    focus: tuple[int, int] | None = None
    removed_metadata: list[str] = field(default_factory=list)
    orientation: int = 1

    @property
    def data_uri(self) -> str:
        b64 = base64.b64encode(self.image_data).decode("ascii")
        return f"data:{_MIME[self.kind]};base64,{b64}"


def load_question(
    path: Path,
    answer: str,
    *,
    aliases: list[str] | None = None,
    hint: str = "",
    choices: list[str] | None = None,
    mode: str = "mixed",
    focus: tuple[int, int] | None = None,
    width: int | None = None,
    keep_metadata: bool = False,
) -> Question:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if not answer.strip():
        raise ValueError("answer must not be empty")
    data = path.read_bytes()
    kind = sniff(data)
    if kind is None:
        raise ValueError(f"{path}: not a JPEG, PNG, GIF, WebP, or SVG image")
    orientation = jpeg_orientation(data) if kind == "jpeg" else 1
    removed: list[str] = []
    if not keep_metadata:
        data, removed = strip_metadata(data, kind)
    data = maybe_resize(data, kind, width)
    if width:
        kind = sniff(data) or kind
    return Question(
        image_data=data,
        kind=kind,
        answer=answer.strip(),
        aliases=[a.strip() for a in (aliases or []) if a.strip()],
        hint=hint.strip(),
        choices=[c.strip() for c in (choices or []) if c.strip()],
        mode=mode,
        focus=focus,
        removed_metadata=removed,
        orientation=orientation,
    )


def load_manifest(path: Path, *, width: int | None = None) -> list[Question]:
    """Manifest: [{"image": "a.jpg", "answer": "...", "hint": "...",
    "aliases": [...], "choices": [...], "mode": "tiles", "focus": [x, y]}]
    Image paths are relative to the manifest file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError("manifest must be a non-empty JSON list")
    questions: list[Question] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict) or "image" not in item or "answer" not in item:
            raise ValueError(f"manifest item {n}: needs 'image' and 'answer'")
        focus = item.get("focus")
        questions.append(
            load_question(
                path.parent / item["image"],
                str(item["answer"]),
                aliases=list(item.get("aliases", [])),
                hint=str(item.get("hint", "")),
                choices=list(item.get("choices", [])),
                mode=str(item.get("mode", "mixed")),
                focus=(int(focus[0]), int(focus[1])) if focus else None,
                width=width,
            )
        )
    return questions


def _question_payload(q: Question, index: int, seed: int) -> dict[str, object]:
    rng = random.Random(seed * 100003 + index)
    mode = q.mode
    if mode == "mixed":
        mode = ("tiles", "blur", "zoom")[index % 3]
    tiles = list(range(24))
    rng.shuffle(tiles)
    focus = q.focus or (rng.randint(25, 75), rng.randint(25, 75))
    choices = list(q.choices)
    if choices and q.answer not in choices:
        choices.append(q.answer)
    rng.shuffle(choices)
    return {
        "img": q.data_uri,
        "mode": mode,
        "tiles": tiles,
        "focus": list(focus),
        "hint": q.hint,
        "choices": choices,
        "hashes": [answer_hash(a) for a in [q.answer, *q.aliases]],
        "reveal": _encode_answer(q.answer),
    }


def build_html(
    questions: list[Question],
    *,
    title: str = "cropquiz",
    seed: int = 7,
    lang: str = "ja",
) -> str:
    if not questions:
        raise ValueError("need at least one question")
    payload = [_question_payload(q, i, seed) for i, q in enumerate(questions)]
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    safe_title = html.escape(title)
    return _TEMPLATE.replace("__TITLE__", safe_title).replace(
        "__LANG__", html.escape(lang, quote=True)
    ).replace("__DATA__", data_json).replace("__STEPS__", str(STEPS))


# ---------------------------------------------------------------- demo

def _svg(body: str, bg: str) -> bytes:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">'
        f'<rect width="800" height="600" fill="{bg}"/>{body}</svg>'
    ).encode()


def demo_questions() -> list[Question]:
    dog = _svg(
        '<circle cx="650" cy="110" r="60" fill="#ffd166"/>'
        '<rect y="430" width="800" height="170" fill="#7fb069"/>'
        '<ellipse cx="400" cy="400" rx="150" ry="80" fill="#bc6c25"/>'
        '<circle cx="545" cy="330" r="62" fill="#dda15e"/>'
        '<path d="M520 285 L495 215 L555 260 Z" fill="#bc6c25"/>'
        '<path d="M260 370 Q180 320 200 255" stroke="#bc6c25" stroke-width="26"'
        ' fill="none" stroke-linecap="round"/>'
        '<rect x="320" y="455" width="26" height="80" fill="#bc6c25"/>'
        '<rect x="465" y="455" width="26" height="80" fill="#bc6c25"/>'
        '<circle cx="565" cy="320" r="8" fill="#222"/>'
        '<circle cx="605" cy="345" r="10" fill="#222"/>',
        "#a8dadc",
    )
    cake = _svg(
        '<rect y="470" width="800" height="130" fill="#f1fa8c"/>'
        '<rect x="230" y="330" width="340" height="140" rx="12" fill="#fff"/>'
        '<rect x="230" y="330" width="340" height="42" rx="12" fill="#ff8fab"/>'
        '<rect x="280" y="225" width="240" height="110" rx="12" fill="#fff"/>'
        '<rect x="280" y="225" width="240" height="38" rx="12" fill="#ff8fab"/>'
        '<circle cx="400" cy="200" r="26" fill="#e63946"/>'
        '<path d="M400 178 Q420 150 445 148" stroke="#2a9d8f" stroke-width="7"'
        ' fill="none"/>'
        '<rect x="315" y="150" width="10" height="70" fill="#ffd166"/>'
        '<rect x="475" y="150" width="10" height="70" fill="#ffd166"/>'
        '<ellipse cx="320" cy="138" rx="11" ry="18" fill="#fb8500"/>'
        '<ellipse cx="480" cy="138" rx="11" ry="18" fill="#fb8500"/>',
        "#ffe5ec",
    )
    train = _svg(
        '<rect y="450" width="800" height="150" fill="#6c757d"/>'
        '<rect x="90" y="180" width="620" height="240" rx="36" fill="#e63946"/>'
        '<rect x="90" y="330" width="620" height="34" fill="#f1faee"/>'
        '<rect x="130" y="220" width="90" height="80" rx="10" fill="#caf0f8"/>'
        '<rect x="250" y="220" width="90" height="80" rx="10" fill="#caf0f8"/>'
        '<rect x="370" y="220" width="90" height="80" rx="10" fill="#caf0f8"/>'
        '<rect x="490" y="220" width="90" height="80" rx="10" fill="#caf0f8"/>'
        '<circle cx="200" cy="455" r="34" fill="#212529"/>'
        '<circle cx="600" cy="455" r="34" fill="#212529"/>'
        '<circle cx="660" cy="390" r="16" fill="#ffd166"/>',
        "#bde0fe",
    )
    return [
        Question(dog, "svg", "犬", ["いぬ", "dog", "柴犬"], "公園で待ってる", mode="tiles"),
        Question(cake, "svg", "ケーキ", ["cake", "ショートケーキ"], "ろうそく2本", mode="blur"),
        Question(train, "svg", "電車", ["train", "でんしゃ"], "赤い車両", mode="zoom"),
    ]


def crc32(data: bytes) -> int:  # small helper for tests building PNG chunks
    return zlib.crc32(data) & 0xFFFFFFFF


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{color-scheme:dark;--bg:#14161c;--card:#1f232e;--ink:#f4f1ea;--mut:#9aa3b2;
--acc:#ffd166;--ok:#7fb069;--ng:#e63946}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:system-ui,-apple-system,"Hiragino Sans","Noto Sans JP",sans-serif;
display:flex;justify-content:center;padding:20px 14px 48px}
main{width:min(680px,100%)}h1{font-size:22px;margin:4px 0 2px}
.sub{color:var(--mut);font-size:13px;margin-bottom:14px}
.bar{display:flex;gap:14px;font-size:14px;color:var(--mut);margin:10px 0}
.bar b{color:var(--ink)}
.stage{position:relative;border-radius:18px;overflow:hidden;background:#000;
aspect-ratio:4/3;box-shadow:0 18px 50px rgba(0,0,0,.45)}
.stage img{width:100%;height:100%;object-fit:cover;display:block;
transition:filter .45s ease,transform .45s ease}
.tiles{position:absolute;inset:0;display:grid;
grid-template-columns:repeat(6,1fr);grid-template-rows:repeat(4,1fr)}
.tile{background:var(--card);border:1px solid rgba(255,255,255,.06);
transition:opacity .4s ease;display:flex;align-items:center;justify-content:center;
color:var(--mut);font-size:20px}
.tile.off{opacity:0;pointer-events:none}
.msg{min-height:28px;font-size:17px;margin:14px 2px 4px;font-weight:700}
.hint{color:var(--mut);font-size:14px;min-height:20px;margin:0 2px}
.row{display:flex;gap:10px;margin-top:14px;flex-wrap:wrap}
input[type=text]{flex:1;min-width:180px;padding:13px 15px;border-radius:12px;
border:1px solid #394050;background:var(--card);color:var(--ink);font-size:17px}
button{padding:13px 18px;border-radius:12px;border:0;font-size:16px;font-weight:700;
cursor:pointer;background:var(--acc);color:#1c1c1c}
button.ghost{background:var(--card);color:var(--ink);border:1px solid #394050}
button:disabled{opacity:.45;cursor:default}
.choices{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}
.choices button{background:var(--card);color:var(--ink);border:1px solid #394050}
.choices button.wrong{background:var(--ng);color:#fff}
.dots{display:flex;gap:6px;margin-top:14px}
.dot{height:8px;flex:1;border-radius:99px;background:#394050}
.dot.on{background:var(--acc)}
.confetti{position:fixed;inset:0;pointer-events:none;overflow:hidden}
.confetti i{position:absolute;top:-14px;width:9px;height:14px;border-radius:2px;
animation:fall 1.6s ease-in forwards}
@keyframes fall{to{transform:translateY(105vh) rotate(560deg);opacity:.2}}
footer{color:var(--mut);font-size:12px;margin-top:26px}
</style>
</head>
<body>
<main>
<h1>__TITLE__</h1>
<div class="sub">少しずつ見える。早く当てるほど高得点。</div>
<div class="bar"><span>問題 <b id="qnum"></b></span>
<span>スコア <b id="score">0</b></span><span>この問題 <b id="worth"></b> 点</span></div>
<div class="stage"><img id="photo" alt="クイズ写真"><div class="tiles" id="tiles"></div></div>
<div class="dots" id="dots"></div>
<p class="msg" id="msg"></p><p class="hint" id="hint"></p>
<div class="choices" id="choices"></div>
<div class="row" id="answerRow">
<input type="text" id="guess" placeholder="何の写真？" autocomplete="off">
<button id="submit">答える</button></div>
<div class="row">
<button class="ghost" id="reveal">もっと見せる</button>
<button class="ghost" id="giveup">答えを見る</button>
<button id="next" hidden>次の問題 →</button>
<button class="ghost" id="share" hidden>結果をコピー</button>
</div>
<footer>cropquiz で作成。写真はこのファイルの中だけ。送信なし。</footer>
</main>
<div class="confetti" id="confetti"></div>
<script>
const DATA=__DATA__, STEPS=__STEPS__;
let qi=0, step=0, wrong=0, total=0, done=false;
const $=id=>document.getElementById(id);
const norm=s=>s.normalize("NFKC").toLowerCase().replace(/[\s\-_・、。,.!！?？'"「」『』()（）]/g,"");
function hash(s){let h=0x811c9dc5;for(const b of new TextEncoder().encode(norm(s))){
h^=b;h=Math.imul(h,0x01000193)>>>0}return h.toString(16).padStart(8,"0")}
const worth=()=>Math.max(100,1000-step*120-wrong*150);
function apply(){
 const q=DATA[qi], img=$("photo"), t=step/STEPS;
 img.style.filter="";img.style.transform="";img.style.transformOrigin="center";
 $("tiles").style.display=q.mode==="tiles"?"grid":"none";
 if(q.mode==="blur"){img.style.filter=`blur(${Math.round(42*(1-t))}px)`;
  img.style.transform="scale(1.12)"}
 if(q.mode==="zoom"){const s=4-3*t;img.style.transform=`scale(${s})`;
  img.style.transformOrigin=q.focus[0]+"% "+q.focus[1]+"%"}
 if(q.mode==="tiles"){const show=Math.round(24*t);
  [...$("tiles").children].forEach((el,i)=>{
   el.classList.toggle("off",q.tiles.indexOf(i)<show)})}
 $("dots").innerHTML=Array.from({length:STEPS},(_,i)=>
  `<div class="dot${i<step?" on":""}"></div>`).join("");
 $("worth").textContent=worth();
 $("reveal").disabled=done||step>=STEPS;
 if(step>=3&&q.hint)$("hint").textContent="ヒント："+q.hint;
}
function start(){
 const q=DATA[qi];step=0;wrong=0;done=false;
 $("qnum").textContent=(qi+1)+" / "+DATA.length;
 $("score").textContent=total;$("msg").textContent="";$("hint").textContent="";
 $("guess").value="";$("next").hidden=true;$("share").hidden=true;
 $("answerRow").style.display=q.choices.length?"none":"flex";
 $("photo").src=q.img;
 $("tiles").innerHTML=Array.from({length:24},()=>'<div class="tile">?</div>').join("");
 $("choices").innerHTML=q.choices.map(c=>
  `<button data-c="${c.replace(/"/g,"&quot;")}">${c}</button>`).join("");
 [...$("choices").children].forEach(b=>b.onclick=()=>judge(b.dataset.c,b));
 apply();$("guess").focus();
}
function finish(ok,btn){
 done=true;step=STEPS;apply();
 const answer=decodeURIComponent(escape(atob(DATA[qi].reveal.split("").reverse().join(""))));
 if(ok){total+=worth();$("msg").textContent="正解！「"+answer+"」 +"+worth()+"点";confetti()}
 else $("msg").textContent="答えは「"+answer+"」";
 $("score").textContent=total;
 if(qi+1<DATA.length)$("next").hidden=false;
 else{$("msg").textContent+="　全問終了。合計 "+total+" 点！";$("share").hidden=false}
}
function judge(text,btn){
 if(done||!text.trim())return;
 if(DATA[qi].hashes.includes(hash(text)))finish(true,btn);
 else{wrong++;if(btn){btn.classList.add("wrong");btn.disabled=true}
  $("msg").textContent="ちがう。もう少し見てみよう。";apply()}
}
function confetti(){
 const colors=["#ffd166","#7fb069","#ff8fab","#4cc9f0","#f4f1ea"];
 for(let i=0;i<60;i++){const el=document.createElement("i");
  el.style.left=Math.random()*100+"vw";
  el.style.background=colors[i%colors.length];
  el.style.animationDelay=(Math.random()*.35)+"s";
  $("confetti").appendChild(el);setTimeout(()=>el.remove(),2200)}
}
$("submit").onclick=()=>judge($("guess").value);
$("guess").addEventListener("keydown",e=>{if(e.key==="Enter")judge($("guess").value)});
$("reveal").onclick=()=>{if(step<STEPS){step++;apply()}};
$("giveup").onclick=()=>{if(!done)finish(false)};
$("next").onclick=()=>{qi++;start()};
$("share").onclick=async()=>{
 const text="cropquiz "+total+"点（"+DATA.length+"問）";
 try{await navigator.clipboard.writeText(text);$("share").textContent="コピーした！"}
 catch(e){$("share").textContent=text}};
document.addEventListener("keydown",e=>{
 if(e.key===" "&&document.activeElement!==$("guess")&&!done){
  e.preventDefault();$("reveal").click()}});
start();
</script>
</body>
</html>
"""

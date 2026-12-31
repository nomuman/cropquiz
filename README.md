# cropquiz

Your family photos are already a quiz. They just need to hide a little.

`cropquiz` turns your own photos into one HTML file: the picture starts
covered, blurred, or zoomed in, and reveals a bit at a time. Earlier
guesses score more. Send the file, play in any browser. No server,
no upload, no account.

![demo](docs/demo.png)

## Try it

```bash
pip install git+https://github.com/nomuman/cropquiz

cropquiz demo                       # 3 questions, no photos needed
cropquiz build dog.jpg --answer "犬" --hint "公園で待ってる"
cropquiz build a.jpg b.jpg --answers "公園,ケーキ"
cropquiz build --manifest examples/quiz.json --out family.html
```

Open the HTML, or send it to family. That is the whole game.

## Why it is safe to share

Photos carry EXIF location. A quiz about "where was this?" should not
answer itself in the file metadata.

Before embedding, cropquiz strips JPEG EXIF/XMP/comments, PNG text and
eXIf chunks, and WebP EXIF/XMP. Check first with:

```bash
cropquiz inspect dog.jpg
# dog.jpg: jpeg 4032x3024 2841KB metadata to strip: EXIF/XMP
```

Nothing leaves your machine. The generated page makes no network calls.
The answer is stored as a hash plus an encoded reveal, so it is not
sitting in plain sight in the source. It is a game, not a secret:
anyone determined can decode it.

## Modes

- `tiles` — 24 tiles lift in a shuffled order
- `blur` — heavy blur clears step by step
- `zoom` — starts zoomed into one spot (`--focus 40,60`), pulls back
- `mixed` — cycles the three (default)

Choices turn the answer box into buttons: `--choices "猫,鳥,犬"`.
Aliases accept more spellings: `--aliases "いぬ,dog"`.
Large photos: `--width 1200` resizes when Pillow is installed.
Without Pillow, photos are embedded as-is. Zero required dependencies.

## Manifest

```json
[
  {"image": "park.jpg", "answer": "公園", "hint": "いつもの散歩コース",
   "mode": "tiles"},
  {"image": "cake.jpg", "answer": "ケーキ",
   "choices": ["プリン", "アイス", "ケーキ"], "mode": "blur"}
]
```

Image paths are relative to the manifest. See `examples/quiz.json`.

## Limits

- Sharing the file shares the photo itself, only without metadata.
  The quiz hides it during play; the picture is inside the file.
- Phone photos that rely on EXIF orientation may appear rotated after
  stripping. cropquiz warns; `--width 1600` (Pillow) bakes rotation in.
- HEIC/AVIF are not supported yet. Convert to JPEG first.
- GIF and SVG are embedded without metadata stripping.
- Scoring is per file, not saved between plays.
- One HTML file gets heavy with many full-size photos. Resize first.

MIT. [日本語](README.ja.md)

"""cropquiz command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core import (
    MODES,
    build_html,
    demo_questions,
    inspect_image,
    load_manifest,
    load_question,
)


def _focus(text: str) -> tuple[int, int]:
    try:
        x, y = (int(part) for part in text.split(",", 1))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("focus must look like 40,60") from exc
    if not (0 <= x <= 100 and 0 <= y <= 100):
        raise argparse.ArgumentTypeError("focus must be within 0-100")
    return x, y


def _split(text: str | None) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cropquiz",
        description="Turn your own photos into a single-file reveal quiz. "
        "No upload, metadata stripped.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="build a quiz from photos or a manifest")
    build.add_argument("photos", nargs="*", help="photo files (JPEG/PNG/GIF/WebP/SVG)")
    build.add_argument("--answer", help="answer for a single photo")
    build.add_argument("--answers", help="comma-separated answers, one per photo")
    build.add_argument("--aliases", help="comma-separated extra accepted answers")
    build.add_argument("--hint", default="")
    build.add_argument("--choices", help="comma-separated choices (adds buttons)")
    build.add_argument("--manifest", help="JSON list of questions")
    build.add_argument("--mode", choices=MODES, default="mixed")
    build.add_argument("--focus", type=_focus, help="zoom focus, e.g. 40,60")
    build.add_argument("--width", type=int, help="resize to this width (needs Pillow)")
    build.add_argument("--title", default="cropquiz")
    build.add_argument("--seed", type=int, default=7)
    build.add_argument("--lang", default="ja")
    build.add_argument(
        "--keep-metadata",
        action="store_true",
        help="do not strip EXIF/text metadata (not recommended for sharing)",
    )
    build.add_argument("--out", default="quiz.html")

    demo = sub.add_parser("demo", help="build a 3-question demo, no photos needed")
    demo.add_argument("--out", default="demo.html")
    demo.add_argument("--title", default="cropquiz demo")

    inspect = sub.add_parser(
        "inspect", help="show size and metadata a build would strip"
    )
    inspect.add_argument("photos", nargs="+")

    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            for name in args.photos:
                path = Path(name)
                data = path.read_bytes()
                info = inspect_image(data)
                dims = f"{info.width}x{info.height}" if info.width else "?"
                meta = ", ".join(info.metadata) or "none"
                print(f"{path}: {info.kind} {dims} {len(data) // 1024}KB "
                      f"metadata to strip: {meta}")
            return 0

        if args.command == "demo":
            questions = demo_questions()
            title = args.title
        elif args.manifest:
            questions = load_manifest(Path(args.manifest), width=args.width)
            title = args.title
        else:
            if not args.photos:
                parser.error("give photos or --manifest")
            answers = _split(args.answers) or ([args.answer] if args.answer else [])
            if len(answers) != len(args.photos):
                parser.error(
                    "need one --answer, or --answers with one answer per photo"
                )
            questions = [
                load_question(
                    Path(photo),
                    answer,
                    aliases=_split(args.aliases) if len(args.photos) == 1 else [],
                    hint=args.hint if len(args.photos) == 1 else "",
                    choices=_split(args.choices) if len(args.photos) == 1 else [],
                    mode=args.mode,
                    focus=args.focus,
                    width=args.width,
                    keep_metadata=args.keep_metadata,
                )
                for photo, answer in zip(args.photos, answers, strict=True)
            ]
            title = args.title

        html_text = build_html(questions, title=title, seed=getattr(args, "seed", 7),
                               lang=getattr(args, "lang", "ja"))
        out = Path(args.out)
        out.write_text(html_text, encoding="utf-8")
        removed = sorted({m for q in questions for m in q.removed_metadata})
        size_kb = out.stat().st_size // 1024
        print(f"{out}: {len(questions)} question(s), {size_kb}KB, single file")
        if removed:
            print(f"stripped metadata: {', '.join(removed)}")
        rotated = [q for q in questions if q.orientation != 1]
        if rotated and not getattr(args, "width", None):
            print("warning: a photo relies on EXIF orientation; stripping it "
                  "may rotate the picture. Rebuild with --width 1600 "
                  "(needs Pillow) to bake the rotation in.")
        if size_kb > 4096:
            print("note: file is large; --width 1200 makes sharing easier")
        print("open it in a browser, or send the file. Nothing was uploaded.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"cropquiz: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

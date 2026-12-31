import json
import struct
import zlib
from pathlib import Path

import pytest

from cropquiz.cli import main
from cropquiz.core import (
    answer_hash,
    build_html,
    demo_questions,
    inspect_image,
    load_manifest,
    load_question,
    normalize_answer,
    sniff,
    strip_metadata,
)


def png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def make_png(with_text: bool = True) -> bytes:
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00\x00\xff\x00" * 2
    parts = [b"\x89PNG\r\n\x1a\n", png_chunk(b"IHDR", ihdr)]
    if with_text:
        parts.append(png_chunk(b"tEXt", b"GPS\x00secret-place"))
        parts.append(png_chunk(b"eXIf", b"II*\x00secret"))
    parts.append(png_chunk(b"IDAT", zlib.compress(raw)))
    parts.append(png_chunk(b"IEND", b""))
    return b"".join(parts)


def make_jpeg() -> bytes:
    def seg(marker: int, payload: bytes) -> bytes:
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload

    exif = seg(0xE1, b"Exif\x00\x00secret-location")
    comment = seg(0xFE, b"secret comment")
    sof = seg(0xC0, b"\x08" + struct.pack(">HH", 480, 640) + b"\x01\x01\x11\x00")
    sos = seg(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x00\x11\x22\xff\xd9"
    return b"\xff\xd8" + exif + comment + sof + sos


def test_sniff_and_inspect_png():
    info = inspect_image(make_png())
    assert info.kind == "png"
    assert (info.width, info.height) == (2, 2)
    assert set(info.metadata) == {"tEXt", "eXIf"}


def test_png_metadata_stripped_image_kept():
    stripped, removed = strip_metadata(make_png(), "png")
    assert b"secret" not in stripped
    assert b"IDAT" in stripped
    assert set(removed) == {"tEXt", "eXIf"}


def test_jpeg_exif_stripped_scan_kept():
    data = make_jpeg()
    info = inspect_image(data)
    assert (info.width, info.height) == (640, 480)
    stripped, removed = strip_metadata(data, "jpeg")
    assert b"secret" not in stripped
    assert stripped.endswith(b"\xff\xd9")
    assert "EXIF/XMP" in removed


def test_webp_exif_stripped_and_size_fixed():
    def chunk(ctype: bytes, payload: bytes) -> bytes:
        pad = b"\x00" if len(payload) % 2 else b""
        return ctype + struct.pack("<I", len(payload)) + payload + pad

    vp8x = chunk(b"VP8X", bytes([0x0C]) + b"\x00\x00\x00" + (99).to_bytes(3, "little")
                 + (49).to_bytes(3, "little"))
    body = b"WEBP" + vp8x + chunk(b"EXIF", b"secret") + chunk(b"XMP ", b"<x/>")
    data = b"RIFF" + struct.pack("<I", len(body)) + body
    stripped, removed = strip_metadata(data, "webp")
    assert b"secret" not in stripped
    assert set(removed) == {"EXIF", "XMP"}
    assert struct.unpack("<I", stripped[4:8])[0] == len(stripped) - 8
    assert inspect_image(data).width == 100


def test_answer_normalization_and_hash():
    assert normalize_answer(" ＤＯＧ！ ") == "dog"
    assert normalize_answer("柴 犬") == "柴犬"
    assert answer_hash("犬") == answer_hash("犬 ")
    assert answer_hash("犬") != answer_hash("猫")


def test_build_html_escapes_and_hides_answer(tmp_path: Path):
    photo = tmp_path / "a.png"
    photo.write_bytes(make_png())
    q = load_question(photo, "秘密の場所", hint="<b>hint</b>", mode="tiles")
    page = build_html([q], title="<script>x</script>")
    assert "<script>x</script>" not in page.split("<script>")[0]
    assert "秘密の場所" not in page  # answer only as hash + encoded reveal
    assert "secret-place" not in page
    assert "data:image/png;base64," in page


def test_choices_include_answer_once(tmp_path: Path):
    photo = tmp_path / "a.png"
    photo.write_bytes(make_png(False))
    q = load_question(photo, "犬", choices=["猫", "鳥"], mode="blur")
    page = build_html([q])
    data = json.loads(page.split("const DATA=")[1].split(", STEPS")[0])
    assert sorted(data[0]["choices"]) == ["犬", "猫", "鳥"]
    assert data[0]["mode"] == "blur"


def test_mixed_mode_cycles(tmp_path: Path):
    photo = tmp_path / "a.png"
    photo.write_bytes(make_png(False))
    questions = [load_question(photo, f"答え{i}") for i in range(3)]
    page = build_html(questions)
    data = json.loads(page.split("const DATA=")[1].split(", STEPS")[0])
    assert [d["mode"] for d in data] == ["tiles", "blur", "zoom"]


def test_manifest_relative_paths(tmp_path: Path):
    (tmp_path / "a.png").write_bytes(make_png(False))
    manifest = tmp_path / "quiz.json"
    manifest.write_text(json.dumps([
        {"image": "a.png", "answer": "犬", "aliases": ["いぬ"], "mode": "zoom",
         "focus": [40, 60]}
    ]), encoding="utf-8")
    questions = load_manifest(manifest)
    assert questions[0].answer == "犬"
    assert questions[0].focus == (40, 60)


def test_bad_inputs(tmp_path: Path):
    photo = tmp_path / "a.txt"
    photo.write_bytes(b"hello")
    with pytest.raises(ValueError):
        load_question(photo, "犬")
    assert sniff(b"hello") is None
    with pytest.raises(ValueError):
        build_html([])


def test_demo_and_cli(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert len(demo_questions()) == 3
    assert main(["demo", "--out", "demo.html"]) == 0
    page = (tmp_path / "demo.html").read_text(encoding="utf-8")
    assert page.count("data:image/svg+xml;base64,") == 3

    photo = tmp_path / "a.png"
    photo.write_bytes(make_png())
    assert main(["inspect", str(photo)]) == 0
    assert main(["build", str(photo), "--answer", "犬", "--out", "q.html"]) == 0
    assert "secret" not in (tmp_path / "q.html").read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["build", str(photo), "--out", "x.html"])


def test_jpeg_orientation_parsed_before_strip(tmp_path: Path):
    from cropquiz.core import jpeg_orientation

    # minimal EXIF: little-endian TIFF, one IFD entry, Orientation=6
    tiff = (b"II*\x00\x08\x00\x00\x00" + struct.pack("<H", 1)
            + struct.pack("<HHIHH", 0x0112, 3, 1, 6, 0)
            + struct.pack("<I", 0))
    payload = b"Exif\x00\x00" + tiff
    seg = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    data = b"\xff\xd8" + seg + make_jpeg()[2:]
    assert jpeg_orientation(data) == 6
    photo = tmp_path / "rot.jpg"
    photo.write_bytes(data)
    q = load_question(photo, "犬")
    assert q.orientation == 6
    assert b"Exif" not in q.image_data

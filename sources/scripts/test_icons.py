#!/usr/bin/env python3
"""Checks for icons/ (standard library only).

    python3 sources/scripts/test_icons.py

- icons/solid and icons/transparent contain exactly the same file names
- names are lowercase kebab-case .png
- every file is a valid PNG, 108x108, 8-bit RGBA
- no text, date or Exif chunks: image editors write the creation time (with
  the editor's time zone) and edit history into them
- the four corners are fully transparent (the solid tiles have rounded
  corners, the transparent icons have no background)
- the preview images exist and every icon appears in icons/README.md
- the icon count stated in README.md and icons/README.md is the real one
- every local path referenced in icons/README.md exists (case-sensitive)
"""
import re
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ICONS = ROOT / "icons"
SIZE = 108
STYLES = ("solid", "transparent")
errors = []


def png_header(path: Path):
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None, "not a PNG file"
    length, ctype = struct.unpack(">I4s", data[8:16])
    if ctype != b"IHDR" or length != 13:
        return None, "missing IHDR"
    ihdr = data[16:29]
    if zlib.crc32(data[12:29]) & 0xFFFFFFFF != struct.unpack(">I", data[29:33])[0]:
        return None, "corrupt IHDR"
    if b"IEND" not in data[-12:]:
        return None, "truncated (no IEND)"
    w, h, depth, color = struct.unpack(">IIBB", ihdr[:10])
    return (w, h, depth, color), None


METADATA = {b"tEXt", b"zTXt", b"iTXt", b"tIME", b"eXIf"}


def png_chunks(data: bytes):
    pos = 8
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        yield ctype, data[pos + 8:pos + 8 + length]
        pos += 12 + length


def corner_alphas(data: bytes):
    """Alpha of the four corners of an 8-bit RGBA, non-interlaced PNG."""
    chunks = list(png_chunks(data))
    w, h = struct.unpack(">II", chunks[0][1][:8])
    if chunks[0][1][12] != 0:
        raise ValueError("interlaced PNG (export without interlacing)")
    raw = zlib.decompress(b"".join(body for ctype, body in chunks if ctype == b"IDAT"))
    stride, bpp = w * 4, 4
    prev, rows = bytearray(stride), []
    for y in range(h):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if kind == 1:
                line[x] = (line[x] + a) & 0xFF
            elif kind == 2:
                line[x] = (line[x] + b) & 0xFF
            elif kind == 3:
                line[x] = (line[x] + (a + b) // 2) & 0xFF
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
            elif kind != 0:
                raise ValueError(f"unknown filter type {kind}")
        rows.append(line)
        prev = line
    return [rows[y][x * 4 + 3] for y in (0, h - 1) for x in (0, w - 1)]


names = {}
for style in STYLES:
    folder = ICONS / style
    if not folder.is_dir():
        errors.append(f"icons/{style}/ is missing")
        names[style] = set()
        continue
    names[style] = {p.name for p in folder.iterdir() if not p.name.startswith(".")}
    for name in sorted(names[style]):
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*\.png", name):
            errors.append(f"icons/{style}/{name}: name must be lowercase kebab-case .png")
            continue
        info, err = png_header(folder / name)
        if err:
            errors.append(f"icons/{style}/{name}: {err}")
        elif info != (SIZE, SIZE, 8, 6):
            errors.append(f"icons/{style}/{name}: expected {SIZE}x{SIZE} 8-bit RGBA, got {info[0]}x{info[1]} depth {info[2]} colour type {info[3]}")
        else:
            data = (folder / name).read_bytes()
            found = sorted({ctype.decode() for ctype, _ in png_chunks(data) if ctype in METADATA})
            if found:
                errors.append(f"icons/{style}/{name}: metadata chunks {', '.join(found)} (strip them)")
            try:
                if any(corner_alphas(data)):
                    errors.append(f"icons/{style}/{name}: corners are not transparent")
            except (ValueError, zlib.error) as e:
                errors.append(f"icons/{style}/{name}: {e}")

a, b = names.get("solid", set()), names.get("transparent", set())
for n in sorted(a - b):
    errors.append(f"{n} exists in solid/ but not in transparent/")
for n in sorted(b - a):
    errors.append(f"{n} exists in transparent/ but not in solid/")

readme = ICONS / "README.md"
if not readme.exists():
    errors.append("icons/README.md is missing")
else:
    text = readme.read_text(encoding="utf-8")
    for style in STYLES:
        if not (ICONS / f"preview-{style}.png").exists():
            errors.append(f"icons/preview-{style}.png is missing (run build_icon_preview.py)")
    for n in sorted(a | b):
        stem = n[:-4]
        if f"`{stem}`" not in text:
            errors.append(f"{stem} is not listed in icons/README.md")
    for doc in (readme, ROOT / "README.md"):
        stated = re.findall(r"(\d+) original\b", doc.read_text(encoding="utf-8"))
        if stated != [str(len(a))]:
            errors.append(f"{doc.relative_to(ROOT)} should say \"{len(a)} original\" once, says {stated or 'nothing'}")
    for ref in set(re.findall(r'(?:src="|\]\()([^")#]+\.(?:png|md))', text)):
        if ref.startswith("http"):
            continue
        target = (ICONS / ref).resolve()
        if not target.exists():
            errors.append(f"icons/README.md links to {ref}, which does not exist")
    # jsDelivr examples on @main must point at real files (URLs pinned to a
    # release tag, such as the old icons at @v2.3.0, serve that tag's files)
    for style, name in set(re.findall(r"@main/icons/(solid|transparent)/([a-z0-9-]+\.png)", text)):
        if name not in names.get(style, set()):
            errors.append(f"icons/README.md uses {style}/{name}, which does not exist")

if errors:
    print("\n".join("FAIL " + e for e in errors))
    print(f"\n{len(errors)} icon check(s) FAILED")
    sys.exit(1)
print(f"icons: {len(a)} icons x {len(STYLES)} styles OK ({SIZE}x{SIZE} RGBA PNG, names match, README complete)")

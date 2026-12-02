"""How wide a caption is in the font that draws it, read from the font file itself.

The trial renderer counted characters, which lets a line of wide Hangul through and
stops a line of narrow Latin text that would have fitted. The width here is the sum
of the glyph advances from the font's ``cmap`` (format 12) and ``hmtx`` tables, so
the check and libass agree on which font they mean. Only the standard library is
used: the image has no Pillow and the project has no runtime dependencies.

The result is an upper bound: libass scales an ASS font size to the font's line
height, which is taller than its em square, so real glyphs come out a little
narrower than ``advance / units_per_em * size``.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Font", "FontError", "load_font"]


class FontError(ValueError):
    """The font file cannot answer a width question."""


@dataclass(frozen=True)
class Font:
    full_name: str
    units_per_em: int
    advances: tuple[int, ...]
    glyphs: dict[int, int]

    def width(self, text: str, size: float) -> float:
        """Pixel width of one line at ``size``; a missing glyph is an error, not a box."""
        total = 0
        for char in text:
            glyph = self.glyphs.get(ord(char))
            if glyph is None:
                raise FontError(f"글꼴에 없는 글자: {char!r}")
            total += self.advances[min(glyph, len(self.advances) - 1)]
        return total * size / self.units_per_em


def _tables(data: bytes, offset: int) -> dict[bytes, tuple[int, int]]:
    (count,) = struct.unpack_from(">H", data, offset + 4)
    tables = {}
    for index in range(count):
        tag, _, start, length = struct.unpack_from(">4sIII", data, offset + 12 + 16 * index)
        if start + length > len(data):
            raise FontError("글꼴 표가 파일 밖을 가리킨다")
        tables[tag] = (start, length)
    return tables


def _full_name(data: bytes, start: int) -> str:
    _, count, strings = struct.unpack_from(">HHH", data, start)
    for index in range(count):
        platform, encoding, _, name_id, length, offset = struct.unpack_from(
            ">6H", data, start + 6 + 12 * index
        )
        if (platform, encoding, name_id) == (3, 1, 4):
            raw = data[start + strings + offset : start + strings + offset + length]
            return raw.decode("utf-16-be")
    return ""


def _cmap(data: bytes, start: int) -> dict[int, int]:
    _, count = struct.unpack_from(">HH", data, start)
    for index in range(count):
        platform, encoding, offset = struct.unpack_from(">HHI", data, start + 4 + 8 * index)
        sub = start + offset
        (form,) = struct.unpack_from(">H", data, sub)
        if (platform, encoding) == (3, 10) and form == 12:
            (groups,) = struct.unpack_from(">I", data, sub + 12)
            glyphs = {}
            for group in range(groups):
                first, last, glyph = struct.unpack_from(">III", data, sub + 16 + 12 * group)
                if last < first or last - first > 0x10FFFF:
                    raise FontError("cmap 묶음이 거꾸로다")
                for code in range(first, last + 1):
                    glyphs[code] = glyph + code - first
            return glyphs
    raise FontError("유니코드 전체 cmap(3,10 형식 12)이 없다")


def _face(data: bytes, offset: int) -> Font:
    tables = _tables(data, offset)
    missing = {b"head", b"hhea", b"hmtx", b"cmap", b"name"} - tables.keys()
    if missing:
        raise FontError(f"글꼴 표가 없다: {sorted(tag.decode() for tag in missing)}")
    (units,) = struct.unpack_from(">H", data, tables[b"head"][0] + 18)
    (metrics,) = struct.unpack_from(">H", data, tables[b"hhea"][0] + 34)
    hmtx, length = tables[b"hmtx"]
    if units == 0 or metrics == 0 or metrics * 4 > length:
        raise FontError("head·hhea·hmtx 값이 맞지 않는다")
    advances = tuple(struct.unpack_from(">H", data, hmtx + 4 * i)[0] for i in range(metrics))
    name = _full_name(data, tables[b"name"][0])
    return Font(name, units, advances, _cmap(data, tables[b"cmap"][0]))


def load_font(path: Path, full_name: str) -> Font:
    """The face called ``full_name`` from a ``.ttc`` collection or a single font file."""
    data = path.read_bytes()
    names: list[str] = []
    try:
        if data[:4] == b"ttcf":
            (count,) = struct.unpack_from(">I", data, 8)
            offsets = struct.unpack_from(f">{count}I", data, 12)
        else:
            offsets = (0,)
        for offset in offsets:
            name = _full_name(data, _tables(data, offset)[b"name"][0])
            names.append(name)
            if name == full_name:
                return _face(data, offset)
    except (struct.error, KeyError) as error:
        raise FontError(f"글꼴 파일을 읽지 못했다: {error}") from error
    raise FontError(f"{path.name}에 {full_name!r}이 없다(있는 것: {names})")

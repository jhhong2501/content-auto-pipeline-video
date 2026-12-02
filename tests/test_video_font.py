"""Caption widths come from the font file; a font that cannot answer is refused."""

import struct
from pathlib import Path

import pytest

from short_video.font import FontError, load_font

NAME = "Test Sans KR Bold"


def _table_name(full_name: str) -> bytes:
    raw = full_name.encode("utf-16-be")
    return struct.pack(">HHH", 0, 1, 18) + struct.pack(">6H", 3, 1, 0x409, 4, len(raw), 0) + raw


def _font(full_name: str = NAME, *, cmap_platform: int = 3) -> bytes:
    """A font with three glyphs: .notdef (500), 'A' (600) and '가' (1000), 1000 units/em."""
    head = bytearray(54)
    struct.pack_into(">H", head, 18, 1000)
    hhea = bytearray(36)
    struct.pack_into(">H", hhea, 34, 3)
    hmtx = struct.pack(">6H", 500, 0, 600, 0, 1000, 0)
    groups = [(ord("A"), ord("A"), 1), (ord("가"), ord("가"), 2)]
    subtable = struct.pack(">HHIII", 12, 0, 16 + 12 * len(groups), 0, len(groups))
    subtable += b"".join(struct.pack(">III", *group) for group in groups)
    cmap = struct.pack(">HH", 0, 1) + struct.pack(">HHI", cmap_platform, 10, 12) + subtable
    tables = {
        b"cmap": cmap,
        b"head": bytes(head),
        b"hhea": bytes(hhea),
        b"hmtx": hmtx,
        b"name": _table_name(full_name),
    }
    offset = 12 + 16 * len(tables)
    directory = struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0)
    body = b""
    for tag, data in tables.items():
        directory += struct.pack(">4sIII", tag, 0, offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return directory + body


def test_width_is_the_sum_of_advances(tmp_path: Path) -> None:
    path = tmp_path / "font.otf"
    path.write_bytes(_font())
    font = load_font(path, NAME)
    assert font.units_per_em == 1000
    assert font.width("A가A", 64) == pytest.approx((600 + 1000 + 600) * 64 / 1000)


def test_a_collection_is_searched_by_full_name(tmp_path: Path) -> None:
    first, second = _font("Other Face"), _font()
    header = struct.pack(">4sHHI", b"ttcf", 1, 0, 2)
    start = len(header) + 8
    offsets = (start, start + len(first))

    def shifted(face: bytes, by: int) -> bytes:
        count = struct.unpack_from(">H", face, 4)[0]
        out = bytearray(face)
        for index in range(count):
            at = 12 + 16 * index + 8
            struct.pack_into(">I", out, at, struct.unpack_from(">I", face, at)[0] + by)
        return bytes(out)

    data = (
        header
        + struct.pack(">2I", *offsets)
        + shifted(first, start)
        + shifted(second, start + len(first))
    )
    path = tmp_path / "font.ttc"
    path.write_bytes(data)
    assert load_font(path, NAME).full_name == NAME
    with pytest.raises(FontError, match="Other Face"):
        load_font(path, "Missing Face")


def test_a_glyph_the_font_lacks_is_an_error_not_a_box(tmp_path: Path) -> None:
    path = tmp_path / "font.otf"
    path.write_bytes(_font())
    with pytest.raises(FontError, match="없는 글자"):
        load_font(path, NAME).width("A😀", 64)


@pytest.mark.parametrize(
    "broken",
    [
        _font(cmap_platform=1),  # no Unicode full-repertoire cmap
        _font()[:40],  # cut off inside the table directory
        b"ttcf" + b"\0" * 8,  # collection header with nothing behind it
    ],
)
def test_a_broken_font_file_is_refused(tmp_path: Path, broken: bytes) -> None:
    path = tmp_path / "font.otf"
    path.write_bytes(broken)
    with pytest.raises(FontError):
        load_font(path, NAME)

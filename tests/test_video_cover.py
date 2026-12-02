"""``face-cover/2`` and ``face-stills/1``: marks are checked before FFmpeg, the file after."""

import json
from pathlib import Path
from typing import Any

import pytest

from short_video import cover as module
from short_video.cover import (
    FORMAT,
    STILLS_FORMAT,
    Mark,
    Still,
    blur_cut,
    blur_place,
    cover,
    cover_command,
    parse_marks,
    parse_stills,
    still_command,
    take_stills,
)
from short_video.render import RenderError

PHOTO = {"format": FORMAT, "source": "door.jpg", "marks": [{"box": [400, 100, 500, 300]}]}
CLIP = {
    "format": FORMAT,
    "source": "door.mp4",
    "marks": [
        {"box": [400, 0, 600, 300], "from": 1.0, "to": 1.8},
        {"box": [10, 10, 20, 20], "from": 1.5, "to": 2.3},
    ],
}


def test_a_blur_is_a_square_around_the_box_larger_than_it() -> None:
    # 200x400 px box on a 2000x2000 picture: 1.5 times its longer side, same middle
    assert blur_place((400, 100, 500, 300), 2000, 2000) == (600, 600, 100)
    # a face a few pixels wide still gets a blur square, and it may hang over
    assert blur_place((0, 0, 2, 2), 1000, 1000) == (24, -11, -11)


def test_a_square_inside_the_picture_is_cut_whole_and_one_over_an_edge_is_cut_short() -> None:
    # wholly inside: the cut is the square itself, at the square's own place
    assert blur_cut((400, 100, 500, 300), 2000, 2000) == (600, 600, 600, 100, 600)
    # over the top left corner: only the part on the picture, and the square is kept
    assert blur_cut((0, 0, 2, 2), 1000, 1000) == (12, 12, 0, 0, 24)
    # over the bottom right corner, from an odd-sized picture: every number is even
    width, height, x, y, side = blur_cut((995, 995, 1000, 1000), 999, 999)
    assert (width, height, x, y, side) == (14, 14, 984, 984, 24)
    assert x + width <= 999 and y + height <= 999


def test_a_photo_takes_one_overlay_per_mark_and_keeps_its_kind() -> None:
    marks = parse_marks(PHOTO)
    assert marks.marks == (Mark((400, 100, 500, 300)),) and not marks.moving
    args = cover_command("ffmpeg", marks, Path("/s"), (2000, 2000), "door.jpg")
    graph = args[args.index("-filter_complex") + 1]
    assert args[args.index("-filter_complex_threads") + 1] == "1"
    assert "split=2[base][s0]" in graph and "crop=600:600:600:100:exact=1" in graph
    assert "[base][t0]overlay=600:100[v0]" in graph and "enable" not in graph
    assert args[-5:] == ["-frames:v", "1", "-q:v", "2", "door.jpg"] and "-n" in args
    png = cover_command("ffmpeg", parse_marks(PHOTO | {"source": "a.png"}), Path("/s"), (9, 9), "a")
    assert "-q:v" not in png


def test_a_clip_holds_each_blur_for_its_seconds_and_copies_the_sound() -> None:
    marks = parse_marks(CLIP)
    assert marks.moving and marks.marks[1] == Mark((10, 10, 20, 20), 1.5, 2.3)
    args = cover_command("ffmpeg", marks, Path("/s"), (2304, 1296), "door.mp4")
    graph = args[args.index("-filter_complex") + 1]
    assert "enable='between(t,1.000,1.800)'[v0]" in graph
    assert "split=3[base][s0][s1]" in graph
    assert "[v0][t1]overlay=" in graph and graph.endswith("enable='between(t,1.500,2.300)'[v1]")
    assert args[args.index("-map") + 1] == "[v1]" and "0:a?" in args
    assert args[args.index("-c:a") + 1] == "copy"


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (PHOTO | {"format": "face-cover/0"}, "format"),
        (PHOTO | {"format": "face-cover/1"}, "format"),
        (PHOTO | {"extra": 1}, "marks 문서"),
        (PHOTO | {"source": "../door.jpg"}, "파일 이름"),
        (PHOTO | {"source": "door.gif"}, "가운데 하나"),
        (PHOTO | {"marks": []}, "1~"),
        (PHOTO | {"marks": [{"box": [400, 100, 500]}]}, "정수 네 개"),
        (PHOTO | {"marks": [{"box": [400, 100, 500.0, 300]}]}, "정수 네 개"),
        (PHOTO | {"marks": [{"box": [500, 100, 400, 300]}]}, "왼쪽<오른쪽"),
        (PHOTO | {"marks": [{"box": [400, 100, 500, 1001]}]}, "왼쪽<오른쪽"),
        (PHOTO | {"marks": [{"box": [400, 100, 500, 300], "from": 0, "to": 1}]}, "시간이 없다"),
        (PHOTO | {"marks": [{"box": [400, 100, 500, 300], "why": "x"}]}, r"marks\[0\]"),
        (CLIP | {"marks": [{"box": [1, 1, 2, 2]}]}, "from"),
        (CLIP | {"marks": [{"box": [1, 1, 2, 2], "from": 2, "to": 2}]}, "뒤여야"),
        (CLIP | {"marks": [{"box": [1, 1, 2, 2], "from": -1, "to": 2}]}, "0 이상"),
    ],
)
def test_broken_marks_are_refused(document: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_marks(document)


def _stills(*stills: dict[str, Any]) -> dict[str, Any]:
    return {"format": STILLS_FORMAT, "stills": list(stills)}


def test_a_still_is_one_frame_cut_and_brought_to_one_width() -> None:
    wanted = parse_stills(
        _stills(
            {"name": "p0", "source": "a.jpg"},
            {"name": "z0", "source": "door.mp4", "at": 3.5, "crop": [100, 200, 300, 600]},
            {"name": "p1", "source": "door.mp4", "every": 0.5, "offset": 0.25},
        )
    )
    assert wanted[2] == Still("p1", "door.mp4", None, None, 0.5, 0.25)
    photo = still_command("ffmpeg", wanted[0], Path("/s"), "p0.jpg")
    assert "-ss" not in photo and photo[photo.index("-vf") + 1] == "scale=1280:-2:flags=lanczos"
    piece = still_command("ffmpeg", wanted[1], Path("/s"), "z0.jpg")
    assert piece[piece.index("-ss") + 1] == "3.500"
    assert piece[piece.index("-vf") + 1].startswith(
        "crop=iw*200/1000:ih*400/1000:iw*100/1000:ih*200"
    )


def test_a_still_may_ask_for_its_long_side_instead() -> None:
    """SV (2026-10-16): a caption frame fits a 960 square; the face cover keeps 1280 wide."""
    (frame, every) = parse_stills(
        _stills(
            {"name": "f0", "source": "door.mp4", "at": 1.0, "long": 960},
            {"name": "e", "source": "door.mp4", "every": 0.5, "long": 960},
        )
    )
    command = still_command("ffmpeg", frame, Path("/s"), "f0.jpg")
    assert command[command.index("-vf") + 1] == (
        "scale=960:960:force_original_aspect_ratio=decrease:flags=lanczos"
    )
    shape = {"door.mp4": {"size": [1080, 1920], "seconds": 1.2}}
    assert {s.long for s in module._spread((every,), shape)} == {960}, "written-out stills keep it"


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"format": "x", "stills": []}, "format"),
        (_stills(), "1~"),
        (_stills({"name": "a b", "source": "a.jpg"}), "name"),
        (_stills({"name": "a", "source": "a.jpg"}, {"name": "a", "source": "b.jpg"}), "두 번"),
        (_stills({"name": "a", "source": "a/b.jpg"}), "파일 이름"),
        (_stills({"name": "a", "source": "a.jpg", "at": 1}), "at과 every"),
        (_stills({"name": "a", "source": "a.mp4"}), "at과 every"),
        (_stills({"name": "a", "source": "a.mp4", "at": 1, "every": 1}), "at과 every"),
        (_stills({"name": "a", "source": "a.mp4", "at": 1, "offset": 1}), "at과 every"),
        (_stills({"name": "a", "source": "a.mp4", "every": 0.01}), "초 이상"),
        (_stills({"name": "a", "source": "a.jpg", "crop": [0, 0, 0, 10]}), "왼쪽<오른쪽"),
        (_stills({"name": "a", "source": "a.jpg", "long": 100}), "long"),
        (_stills({"name": "a", "source": "a.jpg", "long": 2000}), "long"),
        (_stills({"name": "a", "source": "a.jpg", "long": 960.0}), "long"),
        (_stills({"name": "a", "source": "a.jpg", "long": True}), "long"),
    ],
)
def test_a_broken_stills_request_is_refused(document: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_stills(document)


class _Tools:
    """FFmpeg and ffprobe stood in: every file reads as ``shapes[name]`` (width, height,
    seconds), a file FFmpeg writes as ``written`` when that is given."""

    def __init__(self, shapes: dict[str, tuple[int, int, float | None]], written: Any = None):
        self.shapes, self.written = shapes, written
        self.ran: list[list[str]] = []

    def __call__(self, args: list[str], cwd: Path | None = None) -> Any:
        tools = self

        class Done:
            stdout = "ffmpeg version test\n"

        if args[0] == "ffprobe":
            path = Path(args[-1])
            made = path.parent.name.startswith(".cover-")
            width, height, seconds = (made and tools.written) or tools.shapes[path.name]
            stream: dict[str, Any] = {"width": width, "height": height}
            if seconds is not None:
                stream["duration"] = str(seconds)
            Done.stdout = json.dumps({"streams": [stream], "format": {}})
        elif "-i" in args:
            assert cwd is not None
            tools.ran.append(args)
            (cwd / args[-1]).write_bytes(b"made")
        return Done()


def _sources(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "source"
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(name.encode())
    return folder


def test_stills_of_a_clip_asked_for_by_interval_are_written_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _Tools({"door.mp4": (2304, 1296, 1.7), "a.jpg": (800, 600, None)})
    monkeypatch.setattr(module, "_run", tools)
    wanted = parse_stills(
        _stills(
            {"name": "p0", "source": "a.jpg"},
            {"name": "p1", "source": "door.mp4", "every": 0.5, "offset": 0.25},
        )
    )
    out = tmp_path / "work" / "look"
    report = take_stills(
        wanted, _sources(tmp_path, "a.jpg", "door.mp4"), out, ffmpeg="ffmpeg", ffprobe="ffprobe"
    )
    # 0.25, 0.75, 1.25: the next would be within a tenth of a second of the end
    assert [(s["name"], s["at"]) for s in report["stills"]] == [
        ("p0", None), ("p1-0", 0.25), ("p1-1", 0.75), ("p1-2", 1.25),
    ]  # fmt: skip
    assert report["sources"]["door.mp4"] == {"size": [2304, 1296], "seconds": 1.7}
    assert sorted(p.name for p in out.iterdir()) == [
        "p0.jpg", "p1-0.jpg", "p1-1.jpg", "p1-2.jpg", "stills.json",
    ]  # fmt: skip
    assert json.loads((out / "stills.json").read_text(encoding="utf-8")) == report


def test_stills_past_the_clip_or_of_a_missing_file_take_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "_run", _Tools({"door.mp4": (2304, 1296, 1.7)}))
    sources, out = _sources(tmp_path, "door.mp4"), tmp_path / "work" / "look"
    for still, message in [
        ({"name": "a", "source": "door.mp4", "at": 5}, "길이를 넘는다"),
        ({"name": "a", "source": "door.mp4", "every": 0.5, "offset": 3}, "짧다"),
        ({"name": "a", "source": "gone.mp4", "at": 1}, "없다"),
    ]:
        with pytest.raises(ValueError, match=message):
            take_stills(
                parse_stills(_stills(still)), sources, out, ffmpeg="ffmpeg", ffprobe="ffprobe"
            )
    assert not out.exists() and not list((tmp_path / "work").glob("*"))


def test_a_covered_clip_is_kept_with_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _Tools({"door.mp4": (2304, 1296, 20.0)}, written=(2304, 1296, 19.95))
    monkeypatch.setattr(module, "_run", tools)
    out = tmp_path / "work" / "cover" / "0"
    report = cover(
        parse_marks(CLIP), _sources(tmp_path, "door.mp4"), out, ffmpeg="ffmpeg", ffprobe="ffprobe"
    )
    assert (out / "door.mp4").read_bytes() == b"made"
    assert report["format"] == "face-cover/2" and "sticker" not in report
    assert report["blur"]["shrink_min"] == 8
    assert report["marks"] == CLIP["marks"] and report["check"]["size"] == [2304, 1296]
    assert json.loads((out / "cover.json").read_text(encoding="utf-8")) == report
    with pytest.raises(FileExistsError):
        cover(parse_marks(CLIP), tmp_path / "source", out, ffmpeg="ffmpeg", ffprobe="ffprobe")


@pytest.mark.parametrize("written", [(1296, 2304, 20.0), (2304, 1296, 12.0), (1152, 648, 20.0)])
def test_a_result_that_is_not_the_same_picture_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: tuple[int, int, float]
) -> None:
    monkeypatch.setattr(module, "_run", _Tools({"door.mp4": (2304, 1296, 20.0)}, written=written))
    out = tmp_path / "work" / "cover" / "0"
    with pytest.raises(RenderError, match="결과 검사 실패"):
        cover(
            parse_marks(CLIP),
            _sources(tmp_path, "door.mp4"),
            out,
            ffmpeg="ffmpeg",
            ffprobe="ffprobe",
        )
    assert not out.exists() and not list(out.parent.iterdir())


@pytest.mark.parametrize(
    ("name", "stream_turn", "frame_turn", "size"),
    [
        # a phone's portrait JPEG: EXIF turn only on the first frame (live 2026-10-15)
        ("a.jpg", None, -90, [3000, 4000]),
        ("a.mp4", 270, 270, [3000, 4000]),
        ("a.jpg", None, 180, [4000, 3000]),
        ("a.jpg", None, None, [4000, 3000]),
    ],
)
def test_a_shape_is_read_as_a_viewer_sees_it(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    stream_turn: int | None,
    frame_turn: int | None,
    size: list[int],
) -> None:
    stream: dict[str, Any] = {"width": 4000, "height": 3000, "duration": "3.0"}
    if stream_turn is not None:
        stream["side_data_list"] = [{"rotation": stream_turn}]
    frame = {} if frame_turn is None else {"side_data_list": [{"rotation": frame_turn}]}

    class Done:
        stdout = json.dumps({"frames": [frame], "streams": [stream]})

    monkeypatch.setattr(module, "_run", lambda args, cwd=None: Done())
    assert module.read_shape("ffprobe", Path(name))["size"] == size


def test_a_mark_after_the_clip_ends_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "_run", _Tools({"door.mp4": (2304, 1296, 1.2)}))
    with pytest.raises(ValueError, match="길이를 넘는다"):
        cover(
            parse_marks(CLIP),
            _sources(tmp_path, "door.mp4"),
            tmp_path / "o",
            ffmpeg="f",
            ffprobe="ffprobe",
        )


def test_a_tiny_edge_box_keeps_a_square_and_at_least_eight_samples() -> None:
    marks = parse_marks(PHOTO | {"marks": [{"box": [0, 0, 1, 1]}]})
    assert blur_place(marks.marks[0].box, 1000, 1000) == (24, -12, -12)
    args = cover_command("ffmpeg", marks, Path("/s"), (1000, 1000), "out")
    graph = args[args.index("-filter_complex") + 1]
    # the square hangs over two edges, so a quarter of it is cut and samples follow
    assert "crop=12:12:0:0:exact=1,format=yuv444p" in graph
    assert "scale=4:4:flags=neighbor,scale=12:12:flags=neighbor,boxblur=3:1" in graph
    assert "[base][t0]overlay=0:0[v0]" in graph
    assert args.count("-i") == 1


def test_no_mark_pads_the_whole_frame_out() -> None:
    """A pad per mark is a copy of the frame per mark: 61 marks on a 4K clip asked for
    over 2GB and the container killed FFmpeg (2026-10-19)."""
    many = parse_marks(PHOTO | {"marks": [{"box": [n, n, n + 20, n + 20]} for n in range(1, 400)]})
    args = cover_command("ffmpeg", many, Path("/s"), (4284, 5712), "big.jpg")
    graph = args[args.index("-filter_complex") + 1]
    assert "pad=" not in graph
    # the colour change that allocates comes after the cut, never before it
    branches = [part for part in graph.split(";") if part.startswith("[s")]
    assert len(branches) == len(many.marks)
    assert all(part.index("crop=") < part.index("format=yuv444p") for part in branches)

"""``short-video-gif/1``: the cut is checked before FFmpeg and the file after it."""

import json
from pathlib import Path
from typing import Any

import pytest

from short_video import gif as module
from short_video.gif import MAX_BYTES, GifCut, build_command, make_gif, parse_cut
from short_video.measure import ClipFacts
from short_video.render import RenderError

CLIP = ClipFacts(20.0, 2304, 1296, 0, 15.0, "h264", True)


def test_a_cut_becomes_one_palette_pass_over_that_piece() -> None:
    cut = parse_cut("door.mp4", 3.0, 7.0, 600, 10)
    assert cut == GifCut("door.mp4", 3.0, 7.0, 600, 10) and cut.length == 4.0
    args = build_command("ffmpeg", cut, Path("/s"), "clip.gif")
    assert args[args.index("-ss") + 1] == "3.000" and args[args.index("-t") + 1] == "4.000"
    graph = args[args.index("-filter_complex") + 1]
    assert "fps=10,scale=600:-2" in graph and "palettegen" in graph and "paletteuse" in graph
    assert args[-3:] == ["-loop", "0", "clip.gif"] and "-n" in args


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"source": "../door.mp4"}, "파일 이름"),
        ({"source": "C:\\door.mp4"}, "파일 이름"),
        ({"start": -1.0}, "길이"),
        ({"end": 3.5}, "길이"),
        ({"end": 12.0}, "길이"),
        ({"width": 200}, "width"),
        ({"width": 601}, "width"),
        ({"width": 1200}, "width"),
        ({"fps": 30}, "fps"),
        ({"fps": 2}, "fps"),
    ],
)
def test_a_broken_cut_is_refused(change: dict[str, Any], message: str) -> None:
    cut: dict[str, Any] = {"source": "door.mp4", "start": 3.0, "end": 7.0, "width": 600, "fps": 10}
    with pytest.raises(ValueError, match=message):
        parse_cut(**(cut | change))


class _Tools:
    """FFmpeg and ffprobe stood in: the GIF is ``size`` bytes and reads as ``stream``."""

    def __init__(self, size: int, stream: dict[str, Any]) -> None:
        self.size, self.stream = size, stream

    def __call__(self, args: list[str], cwd: Path | None = None) -> Any:
        tools = self

        class Done:
            stdout = "ffmpeg version test\n"
            stderr = ""

        if args[0] == "ffmpeg" and args[-1] == "clip.gif":
            assert cwd is not None
            (cwd / "clip.gif").write_bytes(b"G" * tools.size)
        elif args[0] == "ffprobe":
            Done.stdout = json.dumps({"streams": [tools.stream]})
        return Done()


def _made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tools: _Tools, **cut: Any) -> Any:
    sources = tmp_path / "source"
    sources.mkdir(exist_ok=True)
    (sources / "door.mp4").write_bytes(b"clip")
    monkeypatch.setattr(module, "_run", tools)
    monkeypatch.setattr(module, "probe", lambda ffprobe, path: CLIP)
    given: dict[str, Any] = {"source": "door.mp4", "start": 3, "end": 7, "width": 600, "fps": 10}
    chosen = parse_cut(**(given | cut))
    return make_gif(chosen, sources, tmp_path / "out", ffmpeg="ffmpeg", ffprobe="ffprobe")


GOOD = {"codec_name": "gif", "width": 600, "height": 338, "nb_read_frames": "40"}


def test_a_checked_gif_lands_in_a_new_folder_with_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _made(tmp_path, monkeypatch, _Tools(1000, GOOD))
    out = tmp_path / "out"
    assert (out / "clip.gif").stat().st_size == 1000
    record = json.loads((out / "gif.json").read_text(encoding="utf-8"))
    assert record == report and record["format"] == "short-video-gif/1"
    assert record["check"] == {
        "size": [600, 338],
        "frames_planned": 40,
        "frames": 40,
        "bytes": 1000,
    }
    assert record["cut"]["source"] == "door.mp4" and len(record["outputs"]["clip.gif"]) == 64
    with pytest.raises(FileExistsError):
        _made(tmp_path, monkeypatch, _Tools(1000, GOOD))


@pytest.mark.parametrize(
    ("size", "stream", "error", "message"),
    [
        (1000, GOOD | {"nb_read_frames": "20"}, RenderError, "프레임 20/40"),
        (1000, GOOD | {"width": 480}, RenderError, "480px"),
        (1000, GOOD | {"codec_name": "png"}, RenderError, "png"),
        (1000, {"codec_name": "gif"}, RenderError, "읽지 못했다"),
        (MAX_BYTES + 1, GOOD, ValueError, "한도"),
    ],
)
def test_a_gif_that_does_not_match_its_cut_is_not_kept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    size: int,
    stream: dict[str, Any],
    error: type[Exception],
    message: str,
) -> None:
    with pytest.raises(error, match=message):
        _made(tmp_path, monkeypatch, _Tools(size, stream))
    assert not (tmp_path / "out").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["source"], "no scratch folder is left"


def test_a_cut_past_the_end_or_a_missing_clip_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match=r"길이 20\.000초"):
        _made(tmp_path, monkeypatch, _Tools(1000, GOOD), start=15, end=21)
    with pytest.raises(ValueError, match="없다"):
        _made(tmp_path, monkeypatch, _Tools(1000, GOOD), source="other.mp4")

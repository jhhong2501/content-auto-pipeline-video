"""What the renderer asks FFmpeg for, without FFmpeg: the graph, the captions, loudness."""

from pathlib import Path
from typing import Any

import pytest

from short_video.measure import ClipFacts
from short_video.plan import parse_plan
from short_video.render import (
    RenderError,
    build_command,
    loudness_filter,
    parse_loudnorm,
    render,
    subtitles,
)

SOUND = ClipFacts(5.0, 3840, 2160, 270, 30.0, "hevc", True)
SILENT = ClipFacts(5.0, 1920, 1080, 0, 30.0, "h264", False)


def _plan(**change: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format": "short-video-plan/3",
        "bundle": "b",
        "cuts": [
            {"source": "a.mp4", "start": 0.5, "end": 3.5, "source_gain_db": -3},
            {"source": "b.mp4", "start": 0, "end": 2},
            {"source": "a.mp4", "start": 3, "end": 5, "transition": "dissolve"},
        ],
        "captions": [
            {"start": 0, "end": 2, "text": "위 자막", "position": "top"},
            {"start": 2, "end": 4, "text": "두 줄\n자막", "position": "middle"},
        ],
    }
    data.update(change)
    return data


def _graph(args: list[str]) -> str:
    return args[args.index("-filter_complex") + 1]


def test_every_cut_keeps_its_sound_and_a_silent_clip_gets_silence() -> None:
    plan = parse_plan(_plan())
    args = build_command("ffmpeg", plan, {"a.mp4": SOUND, "b.mp4": SILENT}, Path("/s"), None, "o")
    graph = _graph(args)
    assert "[0:a]" in graph and "volume=-3.0dB" in graph
    assert "[1:a]" not in graph and "anullsrc=r=48000" in graph
    assert "afade=t=in:d=0.03" in graph
    assert "concat=n=2:v=1:a=1" in graph
    assert "xfade=transition=fade:duration=0.3:offset=4.700" in graph
    assert "acrossfade=d=0.3" in graph
    assert "subtitles=filename=captions.ass" in graph
    assert "[music]" not in graph and "loudnorm" not in graph
    assert args[len(args) - 1 - args[::-1].index("-t") + 1] == "6.700"  # the output's -t
    assert args[-1] == "o" and "pcm_s24le" in args
    assert args.count("-threads") >= 4  # one per input and the encoder: pids_limit


def test_a_cut_shown_whole_sits_on_a_blurred_copy_and_a_wide_plan_is_wide() -> None:
    cuts = [
        {"source": "a.mp4", "start": 0, "end": 3, "fit": "contain"},
        {"source": "b.mp4", "start": 0, "end": 2},
    ]
    upright = parse_plan(_plan(cuts=cuts, captions=[]))
    facts = {"a.mp4": SOUND, "b.mp4": SILENT}
    graph = _graph(build_command("ffmpeg", upright, facts, Path("/s"), None, "o"))
    assert "[0:v]setpts=PTS-STARTPTS,split=2[whole0][back0]" in graph
    assert "boxblur" in graph and "scale=1080:1920[blur0]" in graph
    assert "[whole0]scale=1080:1920:force_original_aspect_ratio=decrease[fit0]" in graph
    assert "[blur0][fit0]overlay=(W-w)/2:(H-h)/2[framed0]" in graph
    assert "[1:v]setpts=PTS-STARTPTS,scale=1080:1920:force_original_aspect_ratio=increase" in graph

    wide = parse_plan(_plan(cuts=cuts, captions=[{"start": 0, "end": 2, "text": "넓게"}],
                            frame="landscape"))  # fmt: skip
    graph = _graph(build_command("ffmpeg", wide, facts, Path("/s"), None, "o"))
    assert "crop=1920:1080:" in graph and "1080:1920" not in graph
    ass = subtitles(wide)
    assert "PlayResX: 1920" in ass and "PlayResY: 1080" in ass
    assert "Style: bottom," in ass and ",2,80,80,110,1" in ass


def test_a_mix_with_no_sound_is_encoded_without_a_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from short_video import render as module

    calls: list[list[str]] = []
    quiet = (
        '{"input_i": "-inf", "input_tp": "-inf", "input_lra": "0.00",'
        ' "input_thresh": "-70.00", "target_offset": "inf"}'
    )

    class Done:
        stderr = quiet
        stdout = ""

    def run(args: list[str], cwd: Path | None = None) -> Done:
        calls.append(args)
        return Done()

    monkeypatch.setattr(module, "_run", run)
    (tmp_path / "mix.mkv").write_bytes(b"x")
    measured = module._normalize("ffmpeg", parse_plan(_plan()), tmp_path)
    assert measured["input_i"] == module.SILENT
    encode = calls[1]
    assert "loudnorm" not in " ".join(encode) and encode[encode.index("-af") + 1].startswith(
        "aresample"
    )


def test_music_is_looped_ducked_and_faded(tmp_path: Path) -> None:
    (tmp_path / "a.mp4").touch()
    (tmp_path / "b.mp4").touch()
    (tmp_path / "song.mp3").touch()
    music = {"file": "song.mp3", "gain_db": -12, "fade_seconds": 1}
    plan = parse_plan(_plan(music=music), sources=tmp_path, music_dir=tmp_path)
    facts = {"a.mp4": SOUND, "b.mp4": SOUND}
    args = build_command("ffmpeg", plan, facts, tmp_path, tmp_path, "o")
    graph = _graph(args)
    assert args[args.index("-stream_loop") + 1] == "-1"
    assert "volume=-12.0dB" in graph and "afade=t=out:st=5.700:d=1.0" in graph
    assert "sidechaincompress" in graph and "amix=inputs=2" in graph
    no_duck = parse_plan(_plan(music=music | {"duck": False}), music_dir=tmp_path)
    assert "sidechaincompress" not in _graph(
        build_command("ffmpeg", no_duck, facts, tmp_path, tmp_path, "o")
    )


def test_a_fast_or_slow_cut_changes_picture_and_sound_together() -> None:
    cuts = [
        {"source": "a.mp4", "start": 0, "end": 4, "speed": 2},
        {"source": "a.mp4", "start": 1, "end": 3, "speed": 0.5},
        {"source": "b.mp4", "start": 0, "end": 2},
    ]
    plan = parse_plan(_plan(cuts=cuts, captions=[], look="vivid"))
    assert plan.duration == 2 + 4 + 2
    args = build_command("ffmpeg", plan, {"a.mp4": SOUND, "b.mp4": SILENT}, Path("/s"), None, "o")
    graph = _graph(args)
    assert args[args.index("-t") + 1] == "4.000"
    assert "[0:v]setpts=(PTS-STARTPTS)/2.0," in graph and "atempo=2.0,apad=whole_dur=2.000" in graph
    assert "[1:v]setpts=(PTS-STARTPTS)/0.5," in graph and "atempo=0.5,apad=whole_dur=4.000" in graph
    assert "[2:v]setpts=PTS-STARTPTS," in graph and graph.count("atempo") == 2
    assert graph.count("0.75/0.79 1/1',eq=saturation=1.1") == 3


def test_a_cut_past_the_end_of_its_clip_is_refused() -> None:
    plan = parse_plan(_plan(cuts=[{"source": "a.mp4", "start": 1, "end": 6}]))
    with pytest.raises(ValueError, match="길이"):
        build_command("ffmpeg", plan, {"a.mp4": SOUND}, Path("/s"), None, "o")


def test_subtitles_have_one_style_per_place_and_keep_line_breaks() -> None:
    text = subtitles(parse_plan(_plan()))
    assert "Style: top,Noto Sans CJK KR,64," in text
    assert ",8,80,160,260,1" in text  # top: alignment, left/right safe margins, margin from top
    assert ",2,80,160,480,1" in text  # bottom stays above the platform's caption area
    assert "WrapStyle: 2" in text
    assert "Dialogue: 0,0:00:02.00,0:00:04.00,middle,,0,0,0,,두 줄\\N자막" in text


LOUDNORM = """[Parsed_loudnorm_0 @ 0x1]
{
	"input_i" : "-24.87",
	"input_tp" : "-3.72",
	"input_lra" : "14.40",
	"input_thresh" : "-35.38",
	"output_i" : "-14.20",
	"target_offset" : "3.61"
}
"""


def test_two_pass_loudness_uses_what_the_first_pass_measured() -> None:
    measured = parse_loudnorm("some log\n" + LOUDNORM)
    assert measured["input_i"] == "-24.87"
    assert loudness_filter(-14, None).endswith("print_format=json")
    second = loudness_filter(-14, measured)
    assert "measured_I=-24.87" in second and "offset=3.61" in second and "linear=true" in second


@pytest.mark.parametrize(
    "broken",
    ["no json at all", LOUDNORM.replace('"input_tp" : "-3.72",', ""), "{ not json }"],
)
def test_missing_loudness_measurements_stop_the_render(broken: str) -> None:
    with pytest.raises(RenderError):
        parse_loudnorm(broken)


def test_an_existing_result_folder_is_not_overwritten(tmp_path: Path) -> None:
    out = tmp_path / "renders" / "plan-01"
    out.mkdir(parents=True)
    (out / "final.mp4").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        render(
            parse_plan(_plan()), tmp_path / "plan.json", tmp_path, None, out,
            ffmpeg="not-called", ffprobe="not-called", font_file=tmp_path / "font",
        )  # fmt: skip
    assert (out / "final.mp4").read_bytes() == b"keep"

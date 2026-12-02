"""Measurements are read from FFmpeg's own output; unreadable clips stop the run."""

from pathlib import Path

import pytest

from short_video.measure import (
    MeasureError,
    measure_bundle,
    parse_metadata,
    parse_probe,
    parse_sound,
)

PHONE = {
    "streams": [
        {
            "codec_type": "video",
            "codec_name": "hevc",
            "width": 3840,
            "height": 2160,
            "avg_frame_rate": "17955000/599083",
            "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}],
        },
        {"codec_type": "audio", "codec_name": "aac"},
    ],
    "format": {"duration": "3.068478"},
}


def test_a_phone_clip_is_portrait_after_its_rotation() -> None:
    facts = parse_probe(PHONE, "a.mp4")
    assert facts.rotation == 270
    assert facts.display_size == (2160, 3840)
    assert facts.fps == pytest.approx(29.971, abs=0.01)
    assert facts.has_audio and facts.duration == pytest.approx(3.068478)


@pytest.mark.parametrize(
    "broken",
    [
        {"streams": [{"codec_type": "audio"}], "format": {"duration": "3"}},
        {"streams": [{"codec_type": "video"}], "format": {}},
        {"streams": [{"codec_type": "video"}], "format": {"duration": "N/A"}},
    ],
)
def test_a_clip_without_video_or_length_is_refused(broken: dict[str, object]) -> None:
    with pytest.raises(MeasureError, match=r"a\.mp4"):
        parse_probe(broken, "a.mp4")


def test_samples_are_one_row_per_frame() -> None:
    text = (
        "frame:0    pts:0       pts_time:0\n"
        "lavfi.signalstats.YAVG=57.8\n"
        "lavfi.blur=4.53\n"
        "frame:1    pts:15      pts_time:0.5\n"
        "lavfi.signalstats.YAVG=58.1\n"
        "lavfi.scd.score=5.064\n"
        "lavfi.scd.time=0.5\n"
        "lavfi.blur=bad\n"
    )
    assert parse_metadata(text) == [
        {"t": 0.0, "brightness": 57.8, "blur": 4.53},
        {"t": 0.5, "brightness": 58.1, "scene": 5.064},
    ]


def test_silence_that_runs_to_the_end_is_closed_at_the_clip_length() -> None:
    text = (
        "[silencedetect @ 0x1] silence_start: -0.002\n"
        "[silencedetect @ 0x1] silence_end: 1.2 | silence_duration: 1.2\n"
        "[silencedetect @ 0x1] silence_start: 2.5\n"
        "  Integrated loudness:\n    I:         -31.7 LUFS\n"
        "  True peak:\n    Peak:      -18.4 dBFS\n"
    )
    sound = parse_sound(text, 3.0)
    assert sound["silences"] == [[0.0, 1.2], [2.5, 3.0]]
    assert sound["integrated_lufs"] == -31.7 and sound["true_peak_dbfs"] == -18.4


def test_no_loudness_line_is_recorded_as_unknown() -> None:
    assert parse_sound("Peak: -inf dBFS", 1.0) == {
        "silences": [],
        "integrated_lufs": None,
        "true_peak_dbfs": None,
    }


def test_a_folder_without_clips_or_a_used_output_is_refused(tmp_path: Path) -> None:
    sources = tmp_path / "source"
    sources.mkdir()
    (sources / "memo.txt").write_text("메모", encoding="utf-8")
    with pytest.raises(MeasureError, match="영상이 없다"):
        measure_bundle("ffmpeg", "ffprobe", sources, tmp_path / "measure", "b")
    (sources / "a.mp4").touch()
    (tmp_path / "measure").mkdir()
    with pytest.raises(FileExistsError):
        measure_bundle("ffmpeg", "ffprobe", sources, tmp_path / "measure", "b")

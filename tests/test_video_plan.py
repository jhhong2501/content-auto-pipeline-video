"""``short-video-plan/3`` is checked before FFmpeg: every broken input below is refused."""

import json
from pathlib import Path
from typing import Any

import pytest

from short_video.font import Font
from short_video.plan import (
    FRAMES,
    MAX_HASHTAGS,
    Fit,
    Frame,
    Look,
    Position,
    Transition,
    load_plan,
    parse_plan,
)

SAFE_WIDTH = FRAMES[Frame.PORTRAIT].safe_width

# Every character 50 units wide on a 100-unit em: 32 px per character at the caption size.
WIDE = Font("Fake", 100, (50,), {code: 0 for code in range(0x20, 0xD7A4)})


def _plan(**change: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format": "short-video-plan/3",
        "bundle": "2026-10-04-test",
        "cuts": [
            {"source": "a.mp4", "start": 0, "end": 3},
            {"source": "b.mp4", "start": 1, "end": 4, "transition": "dissolve"},
        ],
        "captions": [{"start": 0, "end": 2, "text": "첫 장면", "position": "top"}],
        "post_text": "게시 문구",
    }
    data.update(change)
    return data


def _sources(tmp_path: Path) -> Path:
    for name in ("a.mp4", "b.mp4"):
        (tmp_path / name).touch()
    return tmp_path


def test_a_valid_plan_and_its_length(tmp_path: Path) -> None:
    plan = parse_plan(_plan(), sources=_sources(tmp_path), font=WIDE)
    assert plan.duration == pytest.approx(3 + 3 - 0.3)
    assert plan.cuts[1].transition is Transition.DISSOLVE
    assert plan.captions[0].position is Position.TOP
    assert plan.look is Look.NATURAL
    assert plan.music is None


def test_load_reads_utf8_json(tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(_plan(), ensure_ascii=False), encoding="utf-8")
    assert load_plan(path, sources=_sources(tmp_path), music_dir=None, font=None).post_text


def test_a_broken_json_file_is_an_input_error(tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="깨졌다"):
        load_plan(path, sources=tmp_path, music_dir=None, font=None)


def test_caption_width_uses_the_font() -> None:
    fits = "가" * (SAFE_WIDTH // 32 - 1)
    parse_plan(_plan(captions=[{"start": 0, "end": 2, "text": fits}]), font=WIDE)
    with pytest.raises(ValueError, match="안전 영역"):
        parse_plan(_plan(captions=[{"start": 0, "end": 2, "text": fits + "가가"}]), font=WIDE)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"format": "short-video-plan/1"}, "format"),
        ({"format": "short-video-plan/2"}, "format"),
        ({"frame": "square"}, "frame"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 3, "fit": "stretch"}]}, "fit"),
        ({"bundle": "../escape"}, "bundle"),
        ({"cuts": []}, "cuts"),
        ({"cuts": [{"source": "../a.mp4", "start": 0, "end": 3}]}, "파일 이름"),
        ({"cuts": [{"source": "C:\\a.mp4", "start": 0, "end": 3}]}, "파일 이름"),
        ({"cuts": [{"source": "missing.mp4", "start": 0, "end": 3}]}, "없다"),
        ({"cuts": [{"source": "a.mp4", "start": 3, "end": 1}]}, "0.5초"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 0.2}]}, "0.5초"),
        ({"cuts": [{"source": "a.mp4", "start": True, "end": 3}]}, "숫자"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": float("nan")}]}, "밖"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 3, "crop_x": 2}]}, "crop_x"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 3, "source_gain_db": 40}]}, "gain"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 3, "transition": "wipe"}]}, "transition"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 2.5}]}, "길이"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 61}]}, "길이"),
        (
            {
                "cuts": [
                    {"source": "a.mp4", "start": 0, "end": 3},
                    {"source": "b.mp4", "start": 0, "end": 0.55, "transition": "dissolve"},
                ]
            },
            "디졸브",
        ),
        ({"captions": [{"start": 0, "end": 9, "text": "끝 밖"}]}, "밖"),
        ({"captions": [{"start": 0, "end": 0.3, "text": "짧다"}]}, "0.5초"),
        ({"captions": [{"start": 0, "end": 2, "text": "{\\b1}굵게"}]}, "ASS"),
        ({"captions": [{"start": 0, "end": 2, "text": "한\n두\n세"}]}, "2줄"),
        ({"captions": [{"start": 0, "end": 2, "text": "위\n"}]}, "빈 줄"),
        ({"captions": [{"start": 0, "end": 2, "text": "   "}]}, "비어"),
        ({"captions": [{"start": 0, "end": 2, "text": "자리", "position": "left"}]}, "position"),
        (
            {
                "captions": [
                    {"start": 0, "end": 2, "text": "하나"},
                    {"start": 1.5, "end": 3, "text": "둘"},
                ]
            },
            "겹친다",
        ),
        ({"captions": "자막"}, "목록"),
        ({"music": {"file": "missing.mp3"}}, "음악 폴더"),
        ({"music": {"file": "a.mp4", "duck": "yes"}}, "duck"),
        ({"look": "neon"}, "look"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 4, "speed": 4}]}, "speed"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 1, "speed": 3}]}, "0.5초 이상"),
        ({"cuts": [{"source": "a.mp4", "start": 0, "end": 1, "speed": 3}]}, "0.5초 이상"),
        ({"loudness_lufs": -5}, "loudness"),
        ({"cover_time": 6}, "cover_time"),
        ({"post_text": 3}, "post_text"),
        ({"post_text": "도어벨 후기 #하나 #둘 #셋 #넷 #다섯 #여섯"}, "해시태그가 6개다"),
    ],
)
def test_a_broken_plan_is_refused(tmp_path: Path, change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_plan(_plan(**change), sources=_sources(tmp_path), music_dir=tmp_path, font=WIDE)


def test_the_plan_accepts_five_hashtags(tmp_path: Path) -> None:
    assert MAX_HASHTAGS == 5
    full = "도어벨 후기 " + " ".join(f"#태그{n}" for n in range(MAX_HASHTAGS))
    plan = parse_plan(_plan(post_text=full), sources=_sources(tmp_path), font=WIDE)
    assert plan.post_text == full


def test_a_wide_frame_has_its_own_safe_width_and_a_cut_may_be_shown_whole(
    tmp_path: Path,
) -> None:
    upright = parse_plan(_plan(), sources=_sources(tmp_path))
    assert upright.frame is Frame.PORTRAIT and upright.cuts[0].fit is Fit.COVER
    assert (upright.canvas.width, upright.canvas.height) == (1080, 1920)
    line = "가" * (SAFE_WIDTH // 32 + 6)  # too wide for an upright frame
    captions = [{"start": 0, "end": 2, "text": line}]
    with pytest.raises(ValueError, match="안전 영역"):
        parse_plan(_plan(captions=captions), font=WIDE)
    wide = parse_plan(
        _plan(
            frame="landscape",
            captions=captions,
            cuts=[{"source": "a.mp4", "start": 0, "end": 4, "fit": "contain"}],
        ),
        font=WIDE,
    )
    assert (wide.canvas.width, wide.canvas.height) == (1920, 1080)
    assert wide.cuts[0].fit is Fit.CONTAIN


def test_captions_in_different_places_may_overlap(tmp_path: Path) -> None:
    captions = [
        {"start": 0, "end": 2, "text": "위", "position": "top"},
        {"start": 1, "end": 3, "text": "아래", "position": "bottom"},
    ]
    assert len(parse_plan(_plan(captions=captions), sources=_sources(tmp_path)).captions) == 2

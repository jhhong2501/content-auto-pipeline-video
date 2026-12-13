"""``short-video-plan/3``: which pieces of which clips, in what order, with what words.

A plan is written by a person (now) or by a model (later, ``short-scene-pick/1``);
either way this module is the check that stands between it and FFmpeg. A plan names
clips by file name only, inside the bundle's pulled ``source/`` folder, so it cannot
reach anything else on the machine. Times are seconds on the source clip (cuts) or on
the finished video (captions, cover).

A cut may be played faster or slower (``speed``, 0.5 to 3); its length on the finished
video is its span on the source divided by that speed.

``/3`` added the frame (an upright short or a wide video for a post's body) and, per
cut, whether the picture fills the frame or is shown whole. ``short-video-plan/2`` and
the trial ``/1`` are not read any more; see the naming registry section 10.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import cast

from short_video.font import Font, FontError

__all__ = [
    "CAPTION_FONT_SIZE",
    "CAPTION_OUTLINE",
    "FORMAT",
    "FPS",
    "FRAMES",
    "MAX_SECONDS",
    "SAFE_FILE",
    "Canvas",
    "Caption",
    "Cut",
    "Fit",
    "Frame",
    "Look",
    "Music",
    "Plan",
    "Position",
    "Transition",
    "load_plan",
    "parse_plan",
]

FORMAT = "short-video-plan/3"
FPS = 30
MIN_SECONDS = 3.0
MAX_SECONDS = 60.0
MIN_CUT_SECONDS = 0.5
MAX_CUTS = 30
MAX_HASHTAGS = 5
"""The Clip app keeps this many hashtags and refuses a paste with more (2026-10-18 live).
The same number is the ``hashtags`` of ``naver_clip_app/ui_profile/1.json``, which is what
the app run itself reads; ``tests/test_video_plan.py`` keeps the two the same."""
CAPTION_FONT_SIZE = 64
CAPTION_OUTLINE = 4
MAX_CAPTION_LINES = 2
DISSOLVE_SECONDS = (0.2, 1.0)
GAIN_DB = (-30.0, 12.0)
SPEED = (0.5, 3.0)
LOUDNESS_LUFS = (-24.0, -9.0)
SAFE_FILE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]+$")
HASHTAG = re.compile(r"#[^\s#]+")


class Frame(StrEnum):
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class Fit(StrEnum):
    COVER = "cover"
    CONTAIN = "contain"


@dataclass(frozen=True)
class Canvas:
    """A frame's pixels and the edges captions keep clear of."""

    width: int
    height: int
    safe_left: int
    safe_right: int
    margin_top: int
    margin_bottom: int

    @property
    def safe_width(self) -> int:
        return self.width - self.safe_left - self.safe_right


FRAMES = {
    # Instagram/YouTube/Clip draw their buttons over the right edge and their caption
    # and account line over the bottom of an upright short; the margins keep text out.
    Frame.PORTRAIT: Canvas(1080, 1920, 80, 160, 260, 480),
    # A wide video sits in a post's body with only the player's bar over the bottom.
    Frame.LANDSCAPE: Canvas(1920, 1080, 80, 80, 60, 110),
}


class Position(StrEnum):
    TOP = "top"
    MIDDLE = "middle"
    BOTTOM = "bottom"


class Transition(StrEnum):
    CUT = "cut"
    DISSOLVE = "dissolve"


class Look(StrEnum):
    NATURAL = "natural"
    BRIGHT = "bright"
    WARM = "warm"
    VIVID = "vivid"


@dataclass(frozen=True)
class Cut:
    source: str
    start: float
    end: float
    crop_x: float = 0.5
    crop_y: float = 0.5
    source_gain_db: float = 0.0
    transition: Transition = Transition.CUT
    fit: Fit = Fit.COVER
    speed: float = 1.0

    @property
    def length(self) -> float:
        """Seconds on the finished video."""
        return (self.end - self.start) / self.speed


@dataclass(frozen=True)
class Caption:
    start: float
    end: float
    text: str
    position: Position = Position.BOTTOM


@dataclass(frozen=True)
class Music:
    file: str
    gain_db: float
    duck: bool
    fade_seconds: float


@dataclass(frozen=True)
class Plan:
    bundle: str
    cuts: tuple[Cut, ...]
    captions: tuple[Caption, ...]
    music: Music | None
    look: Look
    dissolve_seconds: float
    loudness_lufs: float
    cover_time: float
    post_text: str
    frame: Frame = Frame.PORTRAIT

    @property
    def canvas(self) -> Canvas:
        return FRAMES[self.frame]

    @property
    def duration(self) -> float:
        """Length of the finished video: every dissolve overlaps two cuts."""
        overlaps = sum(
            self.dissolve_seconds for cut in self.cuts[1:] if cut.transition is Transition.DISSOLVE
        )
        return sum(cut.length for cut in self.cuts) - overlaps


def _row(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{where}: 객체여야 한다")
    return cast(dict[str, object], value)


def _number(value: object, where: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where}: 숫자여야 한다")
    result = float(value)
    if not math.isfinite(result) or not low <= result <= high:
        raise ValueError(f"{where}: {low}~{high} 밖이다({value})")
    return result


def _file_name(value: object, where: str) -> str:
    if not isinstance(value, str) or not SAFE_FILE.match(value) or value in {".", ".."}:
        raise ValueError(f"{where}: 폴더 없는 파일 이름이어야 한다")
    return value


def _choice[E: StrEnum](kind: type[E], value: object, where: str) -> E:
    for item in kind:
        if item.value == value:
            return item
    raise ValueError(f"{where}: {[item.value for item in kind]} 중 하나여야 한다")


def _cut(raw: object, where: str, sources: Path | None) -> Cut:
    row = _row(raw, where)
    source = _file_name(row.get("source"), f"{where}.source")
    if sources is not None and not (sources / source).is_file():
        raise ValueError(f"{where}.source: 원본 폴더에 {source}가 없다")
    cut = Cut(
        source,
        _number(row.get("start"), f"{where}.start", 0, 3600),
        _number(row.get("end"), f"{where}.end", 0, 3600),
        _number(row.get("crop_x", 0.5), f"{where}.crop_x", 0, 1),
        _number(row.get("crop_y", 0.5), f"{where}.crop_y", 0, 1),
        _number(row.get("source_gain_db", 0), f"{where}.source_gain_db", *GAIN_DB),
        _choice(Transition, row.get("transition", "cut"), f"{where}.transition"),
        _choice(Fit, row.get("fit", "cover"), f"{where}.fit"),
        _number(row.get("speed", 1), f"{where}.speed", *SPEED),
    )
    if cut.length < MIN_CUT_SECONDS:
        raise ValueError(f"{where}: 컷은 {MIN_CUT_SECONDS}초 이상이어야 한다")
    return cut


def _caption(
    raw: object, where: str, duration: float, font: Font | None, safe_width: int
) -> Caption:
    row = _row(raw, where)
    text = row.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{where}.text: 비어 있다")
    if any(char in text for char in "\\{}\r\t"):
        raise ValueError(f"{where}.text: ASS 제어 문자(\\ {{ }})나 CR·탭이 있다")
    lines = text.split("\n")
    if len(lines) > MAX_CAPTION_LINES or any(not line.strip() for line in lines):
        raise ValueError(f"{where}.text: 빈 줄 없이 {MAX_CAPTION_LINES}줄까지다")
    if font is not None:
        for line in lines:
            try:
                width = font.width(line, CAPTION_FONT_SIZE) + 2 * CAPTION_OUTLINE
            except FontError as error:
                raise ValueError(f"{where}.text: {error}") from error
            if width > safe_width:
                raise ValueError(
                    f"{where}.text: {line!r} 폭 {width:.0f}px가 안전 영역 {safe_width}px를 넘는다"
                )
    caption = Caption(
        _number(row.get("start"), f"{where}.start", 0, duration),
        _number(row.get("end"), f"{where}.end", 0, duration),
        text,
        _choice(Position, row.get("position", "bottom"), f"{where}.position"),
    )
    if caption.end - caption.start < 0.5:
        raise ValueError(f"{where}: 자막은 0.5초 이상 보여야 한다")
    return caption


def _music(raw: object, music_dir: Path | None) -> Music | None:
    if raw is None:
        return None
    row = _row(raw, "music")
    name = _file_name(row.get("file"), "music.file")
    if music_dir is not None and not (music_dir / name).is_file():
        raise ValueError(f"music.file: 음악 폴더에 {name}이 없다")
    duck = row.get("duck", True)
    if not isinstance(duck, bool):
        raise ValueError("music.duck: true/false여야 한다")
    return Music(
        name,
        _number(row.get("gain_db", -14), "music.gain_db", *GAIN_DB),
        duck,
        _number(row.get("fade_seconds", 1.0), "music.fade_seconds", 0, 5),
    )


def parse_plan(
    data: object,
    *,
    sources: Path | None = None,
    music_dir: Path | None = None,
    font: Font | None = None,
) -> Plan:
    """Every rule a plan must keep before FFmpeg sees it; any break is a ``ValueError``.

    ``sources`` and ``music_dir`` check that named files exist; ``font`` checks caption
    widths. Each is skipped when ``None`` so the shape can be checked on its own.
    """
    row = _row(data, "plan")
    if row.get("format") != FORMAT:
        raise ValueError(f"format: {FORMAT}이어야 한다")
    bundle = _file_name(row.get("bundle"), "bundle")
    frame = _choice(Frame, row.get("frame", "portrait"), "frame")
    raw_cuts = row.get("cuts")
    if not isinstance(raw_cuts, list) or not 1 <= len(raw_cuts) <= MAX_CUTS:
        raise ValueError(f"cuts: 1~{MAX_CUTS}개여야 한다")
    cuts = tuple(_cut(raw, f"cuts[{i}]", sources) for i, raw in enumerate(raw_cuts))
    dissolve = _number(row.get("dissolve_seconds", 0.3), "dissolve_seconds", *DISSOLVE_SECONDS)
    for index, cut in enumerate(cuts[1:], start=1):
        if cut.transition is Transition.DISSOLVE and min(cut.length, cuts[index - 1].length) <= (
            2 * dissolve
        ):
            raise ValueError(f"cuts[{index}]: 디졸브 {dissolve}초에 비해 앞뒤 컷이 짧다")
    shape = Plan(bundle, cuts, (), None, Look.NATURAL, dissolve, -14.0, 0.0, "")
    duration = shape.duration
    if not MIN_SECONDS <= duration <= MAX_SECONDS:
        raise ValueError(f"길이 {duration:.2f}초: {MIN_SECONDS}~{MAX_SECONDS}초여야 한다")
    raw_captions = row.get("captions", [])
    if not isinstance(raw_captions, list):
        raise ValueError("captions: 목록이어야 한다")
    captions = tuple(
        _caption(raw, f"captions[{i}]", duration, font, FRAMES[frame].safe_width)
        for i, raw in enumerate(raw_captions)
    )
    for position in Position:
        spans = sorted((c.start, c.end) for c in captions if c.position is position)
        for (_, end), (start, _) in pairwise(spans):
            if start < end:
                raise ValueError(f"captions: 같은 자리({position})의 자막이 겹친다")
    post_text = row.get("post_text", "")
    if not isinstance(post_text, str):
        raise ValueError("post_text: 문자열이어야 한다")
    tags = HASHTAG.findall(post_text)
    if len(tags) > MAX_HASHTAGS:
        raise ValueError(f"post_text: 해시태그가 {len(tags)}개다({MAX_HASHTAGS}개까지)")
    return Plan(
        bundle,
        cuts,
        captions,
        _music(row.get("music"), music_dir),
        _choice(Look, row.get("look", "natural"), "look"),
        dissolve,
        _number(row.get("loudness_lufs", -14), "loudness_lufs", *LOUDNESS_LUFS),
        _number(row.get("cover_time", 0), "cover_time", 0, duration - 1 / FPS),
        post_text,
        frame,
    )


def load_plan(path: Path, *, sources: Path, music_dir: Path | None, font: Font | None) -> Plan:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"계획 JSON이 깨졌다: {error}") from error
    return parse_plan(data, sources=sources, music_dir=music_dir, font=font)

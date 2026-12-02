"""Faces obscured with mosaic and blur on photos and clips: ``face-cover/2``.

The model locates faces; this module takes stills (``face-stills/1``) and obscures
marked squares, GROW times the longer box side, keeping picture size and clip audio.
User decision 2026-10-18 replaces the earlier sticker covering.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from short_video.hashing import hash_file
from short_video.plan import SAFE_FILE
from short_video.render import RenderError

__all__ = [
    "FORMAT",
    "GROW",
    "STILLS_FORMAT",
    "STILL_WIDTH",
    "Mark",
    "Marks",
    "Still",
    "blur_cut",
    "blur_place",
    "cover",
    "cover_command",
    "parse_marks",
    "parse_stills",
    "still_command",
    "take_stills",
]

FORMAT = "face-cover/2"
STILLS_FORMAT = "face-stills/1"
PHOTOS = frozenset({".jpg", ".jpeg", ".png"})
CLIPS = frozenset({".mp4", ".mov"})
THOUSAND = 1000
GROW = 1.5
SMALLEST = 24
# Eight samples keep tiny regions valid; a sixteenth discards fine facial detail.
SHRINK_MIN = 8
SHRINK_DIVISOR = 16
# Smooth mosaic block edges over about an eighth of the covered square.
BLUR_DIVISOR = 8
STILL_WIDTH = 1280
LONG_RANGE = (160, STILL_WIDTH)
"""The ``long`` side a still may ask for instead of :data:`STILL_WIDTH` wide."""
MAX_MARKS = 400
MAX_STILLS = 400
LENGTH_SLACK = 0.2
EVERY_LEAST = 0.2

Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class Mark:
    box: Box
    start: float | None = None
    end: float | None = None


@dataclass(frozen=True)
class Marks:
    source: str
    marks: tuple[Mark, ...]

    @property
    def moving(self) -> bool:
        return Path(self.source).suffix.lower() in CLIPS


@dataclass(frozen=True)
class Still:
    """One picture to take: ``source`` (at ``at`` seconds of a clip), cut to ``crop``.

    A clip asked for with ``every`` instead is taken again and again, from ``offset``
    seconds on, as ``<name>-<n>``: the asker does not know how long the clip is.

    ``long`` fits the picture in a square of that side instead of :data:`STILL_WIDTH`
    wide (2026-10-16, SV: a portrait frame 1280 wide is 2276 tall, and a caption is
    read as well from 960; the face cover keeps its width).
    """

    name: str
    source: str
    at: float | None = None
    crop: Box | None = None
    every: float | None = None
    offset: float = 0.0
    long: int | None = None


def _source(value: object, where: str) -> str:
    if not isinstance(value, str) or not SAFE_FILE.match(value) or value in {".", ".."}:
        raise ValueError(f"{where}: 폴더 없는 파일 이름이어야 한다")
    if Path(value).suffix.lower() not in PHOTOS | CLIPS:
        raise ValueError(f"{where}: {sorted(PHOTOS | CLIPS)} 가운데 하나여야 한다")
    return value


def _box(value: object, where: str) -> Box:
    if (
        not isinstance(value, list)
        or len(value) != 4
        or any(isinstance(n, bool) or not isinstance(n, int) for n in value)
    ):
        raise ValueError(f"{where}: 정수 네 개 [왼쪽, 위, 오른쪽, 아래]여야 한다")
    left, top, right, bottom = value
    if not (0 <= left < right <= THOUSAND and 0 <= top < bottom <= THOUSAND):
        raise ValueError(f"{where}: 0~{THOUSAND} 안에서 왼쪽<오른쪽, 위<아래여야 한다")
    return left, top, right, bottom


def _seconds(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise ValueError(f"{where}: 0 이상의 초여야 한다")
    return float(value)


def _keys(item: object, allowed: set[str], where: str) -> dict[str, Any]:
    if not isinstance(item, dict) or not set(item) <= allowed:
        raise ValueError(f"{where}: {sorted(allowed)}만 가진 객체여야 한다")
    return item


def parse_marks(document: object) -> Marks:
    """Every rule a marks file keeps before FFmpeg sees it; any break is a ``ValueError``."""
    top = _keys(document, {"format", "source", "marks"}, "marks 문서")
    if top.get("format") != FORMAT:
        raise ValueError(f"format: {FORMAT}이어야 한다")
    source = _source(top.get("source"), "source")
    moving = Path(source).suffix.lower() in CLIPS
    listed = top.get("marks")
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_MARKS:
        raise ValueError(f"marks: 1~{MAX_MARKS}개여야 한다(가릴 얼굴이 없으면 가리지 않는다)")
    marks = []
    for n, raw in enumerate(listed):
        where = f"marks[{n}]"
        item = _keys(raw, {"box", "from", "to"}, where)
        box = _box(item.get("box"), f"{where}.box")
        if not moving:
            if "from" in item or "to" in item:
                raise ValueError(f"{where}: 사진의 표시에는 시간이 없다")
            marks.append(Mark(box))
            continue
        start = _seconds(item.get("from"), f"{where}.from")
        end = _seconds(item.get("to"), f"{where}.to")
        if end <= start:
            raise ValueError(f"{where}: to가 from보다 뒤여야 한다")
        marks.append(Mark(box, start, end))
    return Marks(source, tuple(marks))


def parse_stills(document: object) -> tuple[Still, ...]:
    top = _keys(document, {"format", "stills"}, "stills 문서")
    if top.get("format") != STILLS_FORMAT:
        raise ValueError(f"format: {STILLS_FORMAT}이어야 한다")
    listed = top.get("stills")
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_STILLS:
        raise ValueError(f"stills: 1~{MAX_STILLS}개여야 한다")
    stills: list[Still] = []
    for n, raw in enumerate(listed):
        where = f"stills[{n}]"
        item = _keys(raw, {"name", "source", "at", "crop", "every", "offset", "long"}, where)
        name = item.get("name")
        if not isinstance(name, str) or not name.isascii() or not name.replace("-", "").isalnum():
            raise ValueError(f"{where}.name: 영문·숫자·-만 쓴다")
        if any(still.name == name for still in stills):
            raise ValueError(f"{where}.name: {name}이 두 번 나온다")
        source = _source(item.get("source"), f"{where}.source")
        moving = Path(source).suffix.lower() in CLIPS
        if ("at" in item) + ("every" in item) != int(moving) or (
            "offset" in item and "every" not in item
        ):
            raise ValueError(f"{where}: 영상에는 at과 every 가운데 하나, 사진에는 둘 다 없다")
        at = _seconds(item["at"], f"{where}.at") if "at" in item else None
        every = _seconds(item["every"], f"{where}.every") if "every" in item else None
        if every is not None and every < EVERY_LEAST:
            raise ValueError(f"{where}.every: {EVERY_LEAST}초 이상이어야 한다")
        offset = _seconds(item.get("offset", 0), f"{where}.offset")
        crop = _box(item["crop"], f"{where}.crop") if "crop" in item else None
        long = item.get("long")
        if long is not None and (
            isinstance(long, bool)
            or not isinstance(long, int)
            or not LONG_RANGE[0] <= long <= LONG_RANGE[1]
        ):
            raise ValueError(f"{where}.long: {LONG_RANGE[0]}~{LONG_RANGE[1]} 정수여야 한다")
        stills.append(Still(name, source, at, crop, every, offset, long))
    return tuple(stills)


def blur_place(box: Box, width: int, height: int) -> tuple[int, int, int]:
    """``(side, x, y)`` in pixels of the blur over ``box`` on a ``width``x``height``
    picture: a square around the box's middle. It may hang over the picture's edge."""
    left, top, right, bottom = box
    wide = (right - left) * width / THOUSAND
    tall = (bottom - top) * height / THOUSAND
    side = max(SMALLEST, round(max(wide, tall) * GROW))
    side += side % 2
    x = round((left + right) * width / (2 * THOUSAND) - side / 2)
    y = round((top + bottom) * height / (2 * THOUSAND) - side / 2)
    return side, x, y


def blur_cut(box: Box, width: int, height: int) -> tuple[int, int, int, int, int]:
    """``(w, h, x, y, side)`` of the part of :func:`blur_place`'s square that is on the
    picture, each number even so an exact cut works on halved colour too.

    The square may hang over an edge, and what hangs over is not in the picture. Cutting
    there instead of padding the whole frame out keeps every mark's filter off a copy of
    the frame: a 2160x3840 clip with 61 marks asked for over 2GB that way and the
    container killed FFmpeg (2026-10-19). ``side`` is the square the cut came from, which
    sets the mosaic and blur sizes whether or not an edge took part of it.
    """
    side, x, y = blur_place(box, width, height)
    left = max(0, x) & ~1
    top = max(0, y) & ~1
    cut_width = min(width, x + side) - left
    cut_height = min(height, y + side) - top
    return cut_width - cut_width % 2, cut_height - cut_height % 2, left, top, side


def still_command(ffmpeg: str, still: Still, sources: Path, output: str) -> list[str]:
    steps = []
    if still.crop is not None:
        left, top, right, bottom = still.crop
        steps.append(
            f"crop=iw*{right - left}/{THOUSAND}:ih*{bottom - top}/{THOUSAND}"
            f":iw*{left}/{THOUSAND}:ih*{top}/{THOUSAND}"
        )
    # one size for the asking: a small crop is enlarged, a large picture reduced
    if still.long is None:
        steps.append(f"scale={STILL_WIDTH}:-2:flags=lanczos")
    else:
        side = still.long
        steps.append(f"scale={side}:{side}:force_original_aspect_ratio=decrease:flags=lanczos")
    seek = [] if still.at is None else ["-ss", f"{still.at:.3f}"]
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-threads", "2",
        *seek, "-i", str(sources / still.source),
        "-frames:v", "1", "-vf", ",".join(steps), "-q:v", "3", output,
    ]  # fmt: skip


def cover_command(
    ffmpeg: str, marks: Marks, sources: Path, size: tuple[int, int], output: str
) -> list[str]:
    count = len(marks.marks)
    graph = [f"[0:v]split={count + 1}[base]" + "".join(f"[s{n}]" for n in range(count))]
    last = "[base]"
    for n, mark in enumerate(marks.marks):
        width, height, x, y, side = blur_cut(mark.box, *size)
        small = max(SHRINK_MIN, side // SHRINK_DIVISOR)
        # Samples in proportion keep the mosaic's blocks square on a cut-down square.
        wide = max(1, round(width * small / side))
        tall = max(1, round(height * small / side))
        radius = min(side // BLUR_DIVISOR, (min(width, height) - 1) // 2)
        when = "" if mark.start is None else f":enable='between(t,{mark.start:.3f},{mark.end:.3f})'"
        # Cut first: the colour change after it is the one buffer this mark holds.
        graph.append(
            f"[s{n}]crop={width}:{height}:{x}:{y}:exact=1,format=yuv444p,"
            f"scale={wide}:{tall}:flags=neighbor,scale={width}:{height}:flags=neighbor,"
            f"boxblur={radius}:1[t{n}]"
        )
        graph.append(f"{last}[t{n}]overlay={x}:{y}{when}[v{n}]")
        last = f"[v{n}]"
    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-threads", "2",
        "-i", str(sources / marks.source),
        # a filter per mark, each with its own threads, ran a clip of fourteen marks
        # into the container's process limit (live 2026-10-12): one thread for all
        "-filter_complex_threads", "1", "-filter_threads", "1",
        "-filter_complex", ";".join(graph), "-map", last,
    ]  # fmt: skip
    if marks.moving:
        args += [
            "-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-preset", "medium",
            "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        ]  # fmt: skip
    else:
        args += ["-frames:v", "1"]
        if Path(marks.source).suffix.lower() != ".png":
            args += ["-q:v", "2"]
    return [*args, output]


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False,
    )  # fmt: skip
    if result.returncode:
        raise RenderError(result.stderr.strip()[-3000:] or f"exit {result.returncode}")
    return result


def read_shape(ffprobe: str, path: Path) -> dict[str, Any]:
    """``{"size": [w, h], "seconds": s or None}`` as a viewer sees the file: a picture
    stored turned (a phone's portrait photo, a turned clip) is read turned back.

    A clip carries its turn on the stream; a JPEG's EXIF turn shows only on its first
    frame (FFmpeg 7.1, live 2026-10-15), and FFmpeg writes the covered photo upright."""
    shown = _run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
         "-show_entries",
         "stream=width,height,duration:stream_side_data=rotation:frame_side_data=rotation"
         ":format=duration",
         "-of", "json", str(path)]
    ).stdout  # fmt: skip
    try:
        document = json.loads(shown)
        stream = document["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        frame = (document.get("frames") or [{}])[0]
        turned = [
            int(d["rotation"])
            for d in [*stream.get("side_data_list", []), *frame.get("side_data_list", [])]
            if "rotation" in d
        ]
        length = stream.get("duration") or document.get("format", {}).get("duration")
        seconds = float(length) if path.suffix.lower() in CLIPS else None
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise RenderError(f"{path.name}의 크기를 읽지 못했다: {error}") from error
    if turned and abs(turned[0]) % 180 == 90:
        width, height = height, width
    return {"size": [width, height], "seconds": seconds}


def _spread(stills: tuple[Still, ...], shapes: dict[str, dict[str, Any]]) -> tuple[Still, ...]:
    """The request with each ``every`` still written out as the moments it means."""
    spread: list[Still] = []
    for still in stills:
        length = shapes[still.source]["seconds"]
        if still.at is not None and length is not None and still.at > length:
            raise ValueError(f"{still.name}: {still.at}초가 {still.source} 길이를 넘는다")
        if still.every is None:
            spread.append(still)
            continue
        count = 0
        # the last frames of a clip cannot always be sought to: stop a little before
        while (at := still.offset + count * still.every) < (length or 0) - 0.1:
            spread.append(
                Still(
                    f"{still.name}-{count}",
                    still.source,
                    round(at, 3),
                    still.crop,
                    long=still.long,
                )
            )
            count += 1
        if not count:
            raise ValueError(f"{still.name}: {still.source}가 offset {still.offset}초보다 짧다")
    if len(spread) > MAX_STILLS:
        raise ValueError(f"그림이 {len(spread)}장이다: 한 번에 {MAX_STILLS}장까지")
    return tuple(spread)


def _new_folder(out: Path) -> Path:
    if out.exists():
        raise FileExistsError(f"{out}가 이미 있다. 결과는 덮어쓰지 않는다")
    out.parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=".cover-", dir=out.parent))


def take_stills(
    stills: tuple[Still, ...], sources: Path, out: Path, *, ffmpeg: str, ffprobe: str
) -> dict[str, Any]:
    """The pictures of a ``face-stills/1`` request as ``<name>.jpg`` and ``stills.json``."""
    for still in stills:
        if not (sources / still.source).is_file():
            raise ValueError(f"원본 폴더에 {still.source}가 없다")
    shapes = {
        source: read_shape(ffprobe, sources / source) for source in {s.source for s in stills}
    }
    stills = _spread(stills, shapes)
    folder = _new_folder(out)
    try:
        for still in stills:
            _run(still_command(ffmpeg, still, sources, f"{still.name}.jpg"), cwd=folder)
            if not (folder / f"{still.name}.jpg").is_file():
                raise RenderError(f"{still.name}: 그림이 나오지 않았다")
        report = {
            "format": STILLS_FORMAT,
            "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "sources": shapes,
            "stills": [
                {"name": s.name, "source": s.source, "at": s.at, "crop": s.crop, "long": s.long}
                for s in stills
            ],
        }
        (folder / "stills.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        folder.rename(out)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return report


def cover(marks: Marks, sources: Path, out: Path, *, ffmpeg: str, ffprobe: str) -> dict[str, Any]:
    """The source with mosaic and blur on every mark, in the new folder ``out``."""
    source = sources / marks.source
    if not source.is_file():
        raise ValueError(f"원본 폴더에 {marks.source}가 없다")
    before = read_shape(ffprobe, source)
    for mark in marks.marks:
        if mark.start is not None and mark.start > (before["seconds"] or 0):
            raise ValueError(f"표시의 from {mark.start}초가 {marks.source} 길이를 넘는다")
    folder = _new_folder(out)
    try:
        width, height = before["size"]
        _run(cover_command(ffmpeg, marks, sources, (width, height), marks.source), cwd=folder)
        after = read_shape(ffprobe, folder / marks.source)
        same = after["size"] == before["size"] and (
            before["seconds"] is None
            or abs((after["seconds"] or 0) - before["seconds"]) <= LENGTH_SLACK
        )
        if not same:
            raise RenderError(f"결과 검사 실패: 원본 {before}, 결과 {after}")
        report = {
            "format": FORMAT,
            "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "ffmpeg": _run([ffmpeg, "-version"]).stdout.splitlines()[0],
            "source": {"file": marks.source, "sha256": hash_file(source), **before},
            "blur": {
                "grow": GROW,
                "smallest": SMALLEST,
                "shrink_min": SHRINK_MIN,
                "shrink_divisor": SHRINK_DIVISOR,
                "blur_divisor": BLUR_DIVISOR,
            },
            "marks": [
                {"box": list(m.box)} | ({} if m.start is None else {"from": m.start, "to": m.end})
                for m in marks.marks
            ],
            "check": after,
            "outputs": {marks.source: hash_file(folder / marks.source)},
        }
        (folder / "cover.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        folder.rename(out)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return report

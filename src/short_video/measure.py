"""What is in each clip, measured by FFmpeg rather than guessed: ``short-video-measure/1``.

For every clip in a bundle's ``source/`` folder this records the stream facts
(ffprobe), two samples a second of brightness (``signalstats`` YAVG), blur
(``blurdetect``) and scene change (``scdet``), the silent stretches and loudness
of the sound, a contact sheet with the time printed on each frame, and a 720p proxy.
A person (now) or a model (later) picks cuts from these; nothing here picks.

A clip FFmpeg cannot read to the end stops the run with ``INPUT_DATA``: it may still
be uploading, so the cause is ``PROBABLE`` rather than ``CONFIRMED``.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

__all__ = [
    "FORMAT",
    "VIDEO_SUFFIXES",
    "ClipFacts",
    "MeasureError",
    "measure_bundle",
    "parse_metadata",
    "parse_probe",
    "parse_sound",
    "probe",
]

FORMAT = "short-video-measure/1"
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v"})
SAMPLES_PER_SECOND = 2
SHEET_COLUMNS = 6
SHEET_FRAME_WIDTH = 270
SILENCE_DB = -35
SILENCE_SECONDS = 0.4
FONT_FILE = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


class MeasureError(RuntimeError):
    """A clip could not be read; ``clip`` names it."""

    def __init__(self, clip: str, message: str) -> None:
        super().__init__(f"{clip}: {message}")
        self.clip = clip


@dataclass(frozen=True)
class ClipFacts:
    duration: float
    width: int
    height: int
    rotation: int
    fps: float
    video_codec: str
    has_audio: bool

    @property
    def display_size(self) -> tuple[int, int]:
        """Width and height as the phone showed them, after the rotation tag."""
        if self.rotation % 180:
            return self.height, self.width
        return self.width, self.height


def _run(args: list[str], clip: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if result.returncode:
        raise MeasureError(clip, result.stderr.strip()[-1500:] or f"exit {result.returncode}")
    return result


def _rate(text: str) -> float:
    top, _, bottom = text.partition("/")
    try:
        value = float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def parse_probe(data: dict[str, Any], clip: str) -> ClipFacts:
    """Stream facts from ``ffprobe -show_streams -show_format`` JSON."""
    streams = cast(list[dict[str, Any]], data.get("streams", []))
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise MeasureError(clip, "영상 스트림이 없다")
    try:
        duration = float(str(data.get("format", {}).get("duration") or video.get("duration")))
    except (TypeError, ValueError):
        raise MeasureError(clip, "길이를 읽지 못했다") from None
    rotation = 0
    for side in cast(list[dict[str, Any]], video.get("side_data_list", [])):
        if "rotation" in side:
            rotation = int(side["rotation"])
    if not rotation and "rotate" in video.get("tags", {}):
        rotation = int(video["tags"]["rotate"])
    return ClipFacts(
        duration=duration,
        width=int(video.get("width", 0)),
        height=int(video.get("height", 0)),
        rotation=rotation % 360,
        fps=round(_rate(str(video.get("avg_frame_rate", "0/1"))), 3),
        video_codec=str(video.get("codec_name", "")),
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
    )


def probe(ffprobe: str, path: Path) -> ClipFacts:
    result = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ],
        path.name,
    )
    return parse_probe(json.loads(result.stdout), path.name)


def parse_metadata(text: str) -> list[dict[str, float]]:
    """``metadata=mode=print`` output → one row per sampled frame."""
    rows: list[dict[str, float]] = []
    keys = {
        "lavfi.signalstats.YAVG": "brightness",
        "lavfi.blur": "blur",
        "lavfi.scd.score": "scene",
    }
    for line in text.splitlines():
        if match := re.match(r"frame:\s*\d+\s+pts:\s*\S+\s+pts_time:\s*([-\d.]+)", line):
            rows.append({"t": round(float(match.group(1)), 3)})
        elif rows and "=" in line:
            key, _, value = line.partition("=")
            if key.strip() in keys:
                try:
                    rows[-1][keys[key.strip()]] = round(float(value), 3)
                except ValueError:
                    continue
    return rows


def parse_sound(text: str, duration: float) -> dict[str, Any]:
    """``silencedetect`` + ``ebur128`` stderr → silent spans and loudness."""
    silences: list[list[float]] = []
    for match in re.finditer(r"silence_(start|end): ([-\d.]+)", text):
        value = round(max(0.0, float(match.group(2))), 3)
        if match.group(1) == "start":
            silences.append([value, round(duration, 3)])
        elif silences:
            silences[-1][1] = value
    integrated = re.findall(r"I:\s+([-\d.]+) LUFS", text)
    peak = re.findall(r"Peak:\s+([-\d.]+|-inf) dBFS", text)
    return {
        "silences": silences,
        "integrated_lufs": float(integrated[-1]) if integrated else None,
        "true_peak_dbfs": float(peak[-1]) if peak and peak[-1] != "-inf" else None,
    }


def _measure_clip(ffmpeg: str, ffprobe: str, clip: Path, out: Path) -> dict[str, Any]:
    facts = probe(ffprobe, clip)
    stem = clip.stem
    samples = out / "samples" / f"{stem}.txt"
    sampled = (
        f"setpts=PTS-STARTPTS,fps={SAMPLES_PER_SECOND},scale=360:-2,signalstats,blurdetect,scdet=threshold=10,"
        f"metadata=mode=print:file={samples.as_posix()}"
    )
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(clip),
            "-vf",
            sampled,
            "-an",
            "-f",
            "null",
            "-",
        ],
        clip.name,
    )
    sound: dict[str, Any] = {"silences": [], "integrated_lufs": None, "true_peak_dbfs": None}
    if facts.has_audio:
        audio = _run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostats",
                "-v",
                "info",
                "-i",
                str(clip),
                "-vn",
                "-af",
                f"silencedetect=noise={SILENCE_DB}dB:d={SILENCE_SECONDS},ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            clip.name,
        )
        sound = parse_sound(audio.stderr, facts.duration)
    rows = math.ceil(facts.duration * SAMPLES_PER_SECOND / SHEET_COLUMNS)
    sheet = out / "sheets" / f"{stem}.jpg"
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-v",
            "error",
            "-n",
            "-i",
            str(clip),
            "-vf",
            f"setpts=PTS-STARTPTS,fps={SAMPLES_PER_SECOND},scale={SHEET_FRAME_WIDTH}:-2,"
            f"drawtext=fontfile={FONT_FILE}:"
            r"text='%{eif\:t\:d}.%{eif\:mod(t*10,10)\:d}s':x=8:y=8:fontsize=28:"
            "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=4,"
            f"tile={SHEET_COLUMNS}x{max(1, rows)}:padding=4:color=black",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(sheet),
        ],
        clip.name,
    )
    proxy = out / "proxy" / f"{stem}.mp4"
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-v",
            "error",
            "-n",
            "-i",
            str(clip),
            "-vf",
            "scale=-2:720",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(proxy),
        ],
        clip.name,
    )
    return {
        "file": clip.name,
        "size": clip.stat().st_size,
        "probe": asdict(facts) | {"display_size": list(facts.display_size)},
        "samples": parse_metadata(samples.read_text(encoding="utf-8")),
        "sound": sound,
        "sheet": sheet.relative_to(out).as_posix(),
        "proxy": proxy.relative_to(out).as_posix(),
    }


def measure_bundle(
    ffmpeg: str, ffprobe: str, sources: Path, out: Path, bundle: str
) -> dict[str, Any]:
    """Measure every clip under ``sources`` into a new ``out`` folder; never overwrites."""
    clips = sorted(p for p in sources.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES)
    if not clips:
        raise MeasureError(bundle, "원본 폴더에 영상이 없다")
    if out.exists():
        raise FileExistsError(f"{out}가 이미 있다. 지우고 다시 재거나 다른 곳을 고른다")
    (out / "sheets").mkdir(parents=True)
    (out / "proxy").mkdir()
    (out / "samples").mkdir()
    version = _run([ffmpeg, "-version"], "ffmpeg").stdout.splitlines()[0]
    report = {
        "format": FORMAT,
        "bundle": bundle,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "ffmpeg": version,
        "samples_per_second": SAMPLES_PER_SECOND,
        "silence": {"noise_db": SILENCE_DB, "min_seconds": SILENCE_SECONDS},
        "clips": [_measure_clip(ffmpeg, ffprobe, clip, out) for clip in clips],
    }
    (out / "measure.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report

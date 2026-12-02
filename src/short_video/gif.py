"""A few seconds of one clip as a looping GIF: ``short-video-gif/1``.

A post that must show a moving picture beside its photos (a sponsored review's
"GIF 1개 이상") takes this file through the photo upload. Nothing is drawn on it: the
piece of the clip, scaled down, with one palette made from those frames.

The result is a new folder holding ``clip.gif`` and ``gif.json`` (the cut, hashes,
frame count and size). A file over ``MAX_BYTES`` is refused rather than kept, since an
upload would refuse it later: shorten the cut, narrow it or lower its rate.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from short_video.hashing import sha256_file
from short_video.measure import probe
from short_video.plan import SAFE_FILE
from short_video.render import RenderError

__all__ = ["FORMAT", "MAX_BYTES", "GifCut", "build_command", "make_gif", "parse_cut"]

FORMAT = "short-video-gif/1"
SECONDS = (1.0, 8.0)
WIDTHS = (240, 800)
RATES = (5, 15)
MAX_BYTES = 10 * 1024 * 1024
FRAME_SLACK = 2


@dataclass(frozen=True)
class GifCut:
    source: str
    start: float
    end: float
    width: int = 600
    fps: int = 10

    @property
    def length(self) -> float:
        return self.end - self.start


def parse_cut(source: str, start: float, end: float, width: int, fps: int) -> GifCut:
    """Every rule a GIF cut keeps before FFmpeg sees it; any break is a ``ValueError``."""
    if not SAFE_FILE.match(source) or source in {".", ".."}:
        raise ValueError("clip: 폴더 없는 파일 이름이어야 한다")
    cut = GifCut(source, float(start), float(end), width, fps)
    if cut.start < 0 or not SECONDS[0] <= cut.length <= SECONDS[1]:
        raise ValueError(f"start·end: 0초부터, 길이 {SECONDS[0]}~{SECONDS[1]}초여야 한다")
    if not WIDTHS[0] <= width <= WIDTHS[1] or width % 2:
        raise ValueError(f"width: {WIDTHS[0]}~{WIDTHS[1]}의 짝수여야 한다")
    if not RATES[0] <= fps <= RATES[1]:
        raise ValueError(f"fps: {RATES[0]}~{RATES[1]}이어야 한다")
    return cut


def build_command(ffmpeg: str, cut: GifCut, sources: Path, output: str) -> list[str]:
    graph = (
        f"[0:v]setpts=PTS-STARTPTS,fps={cut.fps},scale={cut.width}:-2:flags=lanczos,"
        "split=2[frames][sample];[sample]palettegen=stats_mode=diff[palette];"
        "[frames][palette]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[out]"
    )
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-threads", "2",
        "-ss", f"{cut.start:.3f}", "-t", f"{cut.length:.3f}", "-i", str(sources / cut.source),
        "-filter_complex", graph, "-map", "[out]", "-loop", "0", output,
    ]  # fmt: skip


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False,
    )  # fmt: skip
    if result.returncode:
        raise RenderError(result.stderr.strip()[-3000:] or f"exit {result.returncode}")
    return result


def _check(ffprobe: str, cut: GifCut, gif: Path) -> dict[str, Any]:
    shown = _run(
        [ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height,nb_read_frames", "-of", "json",
         str(gif)]
    ).stdout  # fmt: skip
    try:
        stream = json.loads(shown)["streams"][0]
        codec, width, height = (
            str(stream["codec_name"]),
            int(stream["width"]),
            int(stream["height"]),
        )
        frames = int(stream["nb_read_frames"])
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise RenderError(f"GIF를 읽지 못했다: {error}") from error
    wanted = round(cut.length * cut.fps)
    size = gif.stat().st_size
    result = {"size": [width, height], "frames_planned": wanted, "frames": frames, "bytes": size}
    if codec != "gif" or width != cut.width or abs(frames - wanted) > FRAME_SLACK:
        raise RenderError(f"결과 검사 실패: {codec} {width}px, 프레임 {frames}/{wanted}")
    if size > MAX_BYTES:
        raise ValueError(
            f"GIF가 {size} B로 한도 {MAX_BYTES} B를 넘는다: 길이·width·fps 가운데 하나를 줄인다"
        )
    return result


def make_gif(cut: GifCut, sources: Path, out: Path, *, ffmpeg: str, ffprobe: str) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out}가 이미 있다. 결과는 덮어쓰지 않는다")
    clip = sources / cut.source
    if not clip.is_file():
        raise ValueError(f"clip: 원본 폴더에 {cut.source}가 없다")
    facts = probe(ffprobe, clip)
    if cut.end > facts.duration + 0.01:
        raise ValueError(f"end {cut.end}초가 {cut.source} 길이 {facts.duration:.3f}초를 넘는다")
    out.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=".gif-", dir=out.parent))
    try:
        _run(build_command(ffmpeg, cut, sources, "clip.gif"), cwd=folder)
        report = {
            "format": FORMAT,
            "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "ffmpeg": _run([ffmpeg, "-version"]).stdout.splitlines()[0],
            "source": {"file": cut.source, "sha256": sha256_file(clip), **asdict(facts)},
            "cut": asdict(cut),
            "check": _check(ffprobe, cut, folder / "clip.gif"),
            "outputs": {"clip.gif": sha256_file(folder / "clip.gif")},
        }
        (folder / "gif.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        folder.rename(out)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return report

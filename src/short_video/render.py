"""Render a checked ``short-video-plan/3`` into a post bundle, then check the file.

The bundle is a new folder holding ``final.mp4`` (the frame of the plan, 30 fps, H.264/AAC),
``cover.jpg``, ``caption.txt`` (the post text), ``plan.json`` (the plan as given),
``frames/`` (one still per caption and a one-a-second sheet, for a person to see
that no caption is cut off) and ``render.json`` (``short-video-render/1``: hashes,
versions, planned and measured length, frame count, loudness).

Sound: every cut keeps its own sound at ``source_gain_db`` with a 30 ms fade at each
edge; a clip without sound gets silence. A cut with a ``speed`` plays its picture and
its sound that much faster or slower (``setpts``, ``atempo``: the pitch stays).
Music, when the plan has it, loops under
that and is pushed down while the clips are loud (``sidechaincompress``). The mix
is brought to ``loudness_lufs`` by two-pass ``loudnorm``: the video and a lossless
mix go to ``mix.mkv``, ``loudnorm`` measures it, and a second pass copies the video
and applies one linear gain. One pass falls short on clips this short (-17.7 LUFS
for a -14 target on the first live bundle). A mix with no sound at all (the clips of
a doorbell camera carry a sound stream of digital silence) has no level to bring
anywhere: it is encoded as it is and the report says ``silent``.

Picture: a cut fills the frame and loses what does not fit (``cover``), or is shown
whole over a blurred, darkened copy of itself (``contain``) -- a wide-angle picture in
an upright frame keeps its width that way.

Nothing is overwritten: the bundle is built in a scratch folder next to ``out`` and
renamed into place only after every check passed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from short_video.hashing import hash_file
from short_video.measure import ClipFacts, probe
from short_video.plan import (
    CAPTION_FONT_SIZE,
    CAPTION_OUTLINE,
    FPS,
    Fit,
    Look,
    Plan,
    Position,
    Transition,
)

__all__ = [
    "FONT_FAMILY",
    "FORMAT",
    "LOUDNESS_TOLERANCE",
    "RenderError",
    "build_command",
    "loudness_filter",
    "parse_loudnorm",
    "render",
    "subtitles",
]

FORMAT = "short-video-render/1"
FONT_FAMILY = "Noto Sans CJK KR"
FONT_DIR = "/usr/share/fonts/opentype/noto"
EDGE_FADE = 0.03
TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11
LOUDNESS_TOLERANCE = 2.0
SILENT = "-inf"
BACKDROP_SHRINK = 4
LOOKS = {
    Look.NATURAL: "",
    Look.BRIGHT: ",eq=brightness=0.03:contrast=1.05:saturation=1.08",
    Look.VIVID: ",curves=all='0/0.02 0.25/0.23 0.75/0.79 1/1',eq=saturation=1.1",
    Look.WARM: ",colorbalance=rs=0.04:gs=0.01:bs=-0.04:rm=0.03:bm=-0.03,eq=saturation=1.05",
}
ALIGNMENT = {Position.TOP: 8, Position.MIDDLE: 5, Position.BOTTOM: 2}
AUDIO_FORMAT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


class RenderError(RuntimeError):
    """FFmpeg failed, or the file it wrote does not match the plan."""


def _ass_time(seconds: float) -> str:
    centiseconds = round(seconds * 100)
    return (
        f"{centiseconds // 360000}:{centiseconds // 6000 % 60:02}:"
        f"{centiseconds // 100 % 60:02}.{centiseconds % 100:02}"
    )


def subtitles(plan: Plan) -> str:
    """ASS file: one style per position, no automatic wrapping (widths were checked)."""
    canvas = plan.canvas
    margin = {
        Position.TOP: canvas.margin_top,
        Position.MIDDLE: 0,
        Position.BOTTOM: canvas.margin_bottom,
    }
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {canvas.width}",
        f"PlayResY: {canvas.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    for position in Position:
        lines.append(
            f"Style: {position.value},{FONT_FAMILY},{CAPTION_FONT_SIZE},&H00FFFFFF,&H00FFFFFF,"
            f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{CAPTION_OUTLINE},1,"
            f"{ALIGNMENT[position]},{canvas.safe_left},{canvas.safe_right},{margin[position]},1"
        )
    lines += [
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for caption in plan.captions:
        text = caption.text.replace("\n", r"\N")
        lines.append(
            f"Dialogue: 0,{_ass_time(caption.start)},{_ass_time(caption.end)},"
            f"{caption.position.value},,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"


def build_command(
    ffmpeg: str,
    plan: Plan,
    facts: dict[str, ClipFacts],
    sources: Path,
    music_dir: Path | None,
    output: str,
) -> list[str]:
    """The whole FFmpeg call; ``captions.ass`` is read from the working folder."""
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-filter_complex_threads", "2"]
    graph: list[str] = []
    look = LOOKS[plan.look]
    wide, high = plan.canvas.width, plan.canvas.height
    for index, cut in enumerate(plan.cuts):
        clip = facts[cut.source]
        if cut.end > clip.duration + 0.01:
            raise ValueError(
                f"cuts[{index}]: 끝 {cut.end}초가 {cut.source} 길이 {clip.duration:.3f}초를 넘는다"
            )
        length = cut.length
        args += ["-ss", f"{cut.start:.3f}", "-t", f"{cut.end - cut.start:.3f}", "-threads", "2"]
        args += ["-i", str(sources / cut.source)]
        timing = "setpts=PTS-STARTPTS" if cut.speed == 1 else f"setpts=(PTS-STARTPTS)/{cut.speed}"
        tempo = "" if cut.speed == 1 else f"atempo={cut.speed},"
        if cut.fit is Fit.CONTAIN:
            small = f"{wide // BACKDROP_SHRINK}:{high // BACKDROP_SHRINK}"
            graph.append(f"[{index}:v]{timing},split=2[whole{index}][back{index}]")
            graph.append(
                f"[back{index}]scale={small}:force_original_aspect_ratio=increase,"
                f"crop={small},boxblur=6:2,eq=brightness=-0.12,scale={wide}:{high}[blur{index}]"
            )
            graph.append(
                f"[whole{index}]scale={wide}:{high}:force_original_aspect_ratio=decrease"
                f"[fit{index}]"
            )
            graph.append(f"[blur{index}][fit{index}]overlay=(W-w)/2:(H-h)/2[framed{index}]")
            framed = f"[framed{index}]"
        else:
            framed = (
                f"[{index}:v]{timing},"
                f"scale={wide}:{high}:force_original_aspect_ratio=increase,"
                f"crop={wide}:{high}:(iw-ow)*{cut.crop_x}:(ih-oh)*{cut.crop_y},"
            )
        graph.append(
            f"{framed}setsar=1,fps={FPS},format=yuv420p{look},"
            f"tpad=stop_mode=clone:stop_duration=0.5,trim=duration={length:.3f},"
            f"setpts=PTS-STARTPTS,fps={FPS},settb=1/{FPS}[v{index}]"
        )
        if clip.has_audio:
            graph.append(
                f"[{index}:a]{AUDIO_FORMAT},asetpts=PTS-STARTPTS,{tempo}"
                f"apad=whole_dur={length:.3f},atrim=duration={length:.3f},"
                f"volume={cut.source_gain_db}dB,afade=t=in:d={EDGE_FADE},"
                f"afade=t=out:st={length - EDGE_FADE:.3f}:d={EDGE_FADE}[a{index}]"
            )
        else:
            graph.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={length:.3f},{AUDIO_FORMAT}[a{index}]"
            )
    video, audio, elapsed = "v0", "a0", plan.cuts[0].length
    for index, cut in enumerate(plan.cuts[1:], start=1):
        if cut.transition is Transition.DISSOLVE:
            fade = plan.dissolve_seconds
            graph.append(
                f"[{video}][v{index}]xfade=transition=fade:duration={fade}:"
                f"offset={elapsed - fade:.3f},settb=1/{FPS}[jv{index}]"
            )
            graph.append(f"[{audio}][a{index}]acrossfade=d={fade}:c1=tri:c2=tri[ja{index}]")
            elapsed += cut.length - fade
        else:
            graph.append(
                f"[{video}][{audio}][v{index}][a{index}]concat=n=2:v=1:a=1[cv{index}][ja{index}]"
            )
            graph.append(f"[cv{index}]fps={FPS},settb=1/{FPS}[jv{index}]")
            elapsed += cut.length
        video, audio = f"jv{index}", f"ja{index}"
    graph.append(f"[{video}]subtitles=filename=captions.ass:fontsdir={FONT_DIR}[vout]")
    total = plan.duration
    if plan.music is not None and music_dir is not None:
        music = plan.music
        args += ["-stream_loop", "-1", "-i", str(music_dir / music.file)]
        fades = ""
        if music.fade_seconds:
            fades = (
                f",afade=t=in:d={music.fade_seconds},"
                f"afade=t=out:st={total - music.fade_seconds:.3f}:d={music.fade_seconds}"
            )
        graph.append(
            f"[{len(plan.cuts)}:a]{AUDIO_FORMAT},atrim=duration={total:.3f},"
            f"asetpts=PTS-STARTPTS,volume={music.gain_db}dB{fades}[music]"
        )
        if music.duck:
            graph.append(f"[{audio}]asplit=2[clips][key]")
            graph.append(
                "[music][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[bed]"
            )
            graph.append("[clips][bed]amix=inputs=2:duration=first:normalize=0[mixed]")
        else:
            graph.append(f"[{audio}][music]amix=inputs=2:duration=first:normalize=0[mixed]")
        audio = "mixed"
    graph.append(f"[{audio}]{AUDIO_FORMAT}[aout]")
    args += [
        "-filter_complex", ";".join(graph),
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total:.3f}",
        "-r", str(FPS),
        "-c:v", "libx264", "-threads", "2", "-preset", "medium", "-crf", "19", "-profile:v", "high",
        "-pix_fmt", "yuv420p",
        "-c:a", "pcm_s24le", "-ar", "48000",
        output,
    ]  # fmt: skip
    return args


def loudness_filter(target: float, measured: dict[str, str] | None) -> str:
    """``loudnorm`` for the measuring pass (``None``) or the linear second pass."""
    base = f"loudnorm=I={target}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
    if measured is None:
        return base + ":print_format=json"
    return (
        f"{base}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
        f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']}:linear=true,{AUDIO_FORMAT}"
    )


def parse_loudnorm(stderr: str) -> dict[str, str]:
    """The JSON block ``loudnorm=print_format=json`` writes at the end of stderr."""
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if start < 0 or end < start:
        raise RenderError("loudnorm 측정값이 없다")
    try:
        values = json.loads(stderr[start : end + 1])
    except json.JSONDecodeError as error:
        raise RenderError(f"loudnorm 측정값을 읽지 못했다: {error}") from error
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not isinstance(values, dict) or not all(isinstance(values.get(k), str) for k in keys):
        raise RenderError("loudnorm 측정값에 필요한 칸이 없다")
    return {key: values[key] for key in keys}


def _normalize(ffmpeg: str, plan: Plan, folder: Path) -> dict[str, str]:
    """Second and third pass: measure the mix, then set its level with one linear gain.
    A mix with no sound in it is only encoded: there is nothing to set."""
    mix = folder / "mix.mkv"
    measured = parse_loudnorm(
        _run(
            [ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-i", str(mix), "-vn",
             "-af", loudness_filter(plan.loudness_lufs, None), "-f", "null", "-"]
        ).stderr
    )  # fmt: skip
    silent = measured["input_i"] == SILENT
    level = AUDIO_FORMAT if silent else loudness_filter(plan.loudness_lufs, measured)
    _run(
        [ffmpeg, "-hide_banner", "-v", "error", "-n", "-i", str(mix),
         "-map", "0:v", "-map", "0:a", "-c:v", "copy",
         "-af", level,
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
         "-movflags", "+faststart", "final.mp4"],
        cwd=folder,
    )  # fmt: skip
    mix.unlink()
    return measured


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False,
    )  # fmt: skip
    if result.returncode:
        raise RenderError(result.stderr.strip()[-3000:] or f"exit {result.returncode}")
    return result


def _check(ffmpeg: str, ffprobe: str, plan: Plan, final: Path, *, silent: bool) -> dict[str, Any]:
    facts = probe(ffprobe, final)
    canvas = plan.canvas
    frames_wanted = round(plan.duration * FPS)
    progress = _run(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(final), "-progress", "pipe:1",
         "-f", "null", "-"]
    ).stdout  # fmt: skip
    counted = re.findall(r"^frame=(\d+)$", progress, re.MULTILINE)
    frames = int(counted[-1]) if counted else 0
    loud = _run(
        [ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-i", str(final), "-vn",
         "-af", "ebur128=peak=true", "-f", "null", "-"]
    ).stderr  # fmt: skip
    integrated = re.findall(r"I:\s+([-\d.]+) LUFS", loud)
    peak = re.findall(r"Peak:\s+([-\d.]+) dBFS", loud)
    result = {
        "size": [facts.width, facts.height],
        "fps": facts.fps,
        "duration_planned": round(plan.duration, 3),
        "duration_measured": round(facts.duration, 3),
        "frames_planned": frames_wanted,
        "frames_decoded": frames,
        "has_audio": facts.has_audio,
        "silent": silent,
        "integrated_lufs": float(integrated[-1]) if integrated else None,
        "true_peak_dbfs": float(peak[-1]) if peak else None,
    }
    problems = []
    if (facts.width, facts.height) != (canvas.width, canvas.height):
        problems.append(f"크기 {facts.width}x{facts.height}")
    if abs(frames - frames_wanted) > 1:
        problems.append(f"프레임 {frames}/{frames_wanted}")
    if abs(facts.duration - plan.duration) > 2 / FPS + 0.05:
        problems.append(f"길이 {facts.duration:.3f}/{plan.duration:.3f}초")
    if not facts.has_audio:
        problems.append("소리 스트림 없음")
    lufs = float(integrated[-1]) if integrated else None
    if not silent and (lufs is None or abs(lufs - plan.loudness_lufs) > LOUDNESS_TOLERANCE):
        problems.append(f"음량 {lufs} LUFS(목표 {plan.loudness_lufs}±{LOUDNESS_TOLERANCE})")
    if problems:
        raise RenderError("결과 검사 실패: " + ", ".join(problems))
    return result


def _stills(ffmpeg: str, plan: Plan, final: Path, folder: Path) -> list[str]:
    frames = folder / "frames"
    frames.mkdir()
    _run(
        [ffmpeg, "-hide_banner", "-v", "error", "-ss", f"{plan.cover_time:.3f}", "-i", str(final),
         "-frames:v", "1", "-q:v", "2", str(folder / "cover.jpg")]
    )  # fmt: skip
    names = []
    for number, caption in enumerate(plan.captions, start=1):
        name = f"caption-{number:02}.jpg"
        middle = (caption.start + caption.end) / 2
        _run(
            [ffmpeg, "-hide_banner", "-v", "error", "-ss", f"{middle:.3f}", "-i", str(final),
             "-frames:v", "1", "-q:v", "3", str(frames / name)]
        )  # fmt: skip
        names.append(f"frames/{name}")
    columns = 6
    rows = -(-int(plan.duration + 0.999) // columns)
    _run(
        [ffmpeg, "-hide_banner", "-v", "error", "-i", str(final), "-vf",
         f"fps=1,scale=270:-2,tile={columns}x{rows}:padding=4:color=black",
         "-frames:v", "1", "-q:v", "3", str(frames / "sheet.jpg")]
    )  # fmt: skip
    return [*names, "frames/sheet.jpg"]


def _build(
    plan: Plan,
    plan_file: Path,
    sources: Path,
    music_dir: Path | None,
    facts: dict[str, ClipFacts],
    folder: Path,
    ffmpeg: str,
    ffprobe: str,
    font_file: Path,
) -> dict[str, Any]:
    (folder / "captions.ass").write_text(subtitles(plan), encoding="utf-8")
    _run(build_command(ffmpeg, plan, facts, sources, music_dir, "mix.mkv"), cwd=folder)
    measured = _normalize(ffmpeg, plan, folder)
    final = folder / "final.mp4"
    checked = _check(ffmpeg, ffprobe, plan, final, silent=measured["input_i"] == SILENT)
    checked["mix_loudness"] = measured
    stills = _stills(ffmpeg, plan, final, folder)
    shutil.copyfile(plan_file, folder / "plan.json")
    (folder / "caption.txt").write_text(plan.post_text.rstrip() + "\n", encoding="utf-8")
    outputs = ["final.mp4", "cover.jpg", "caption.txt", "plan.json", "captions.ass", *stills]
    music = None
    if plan.music is not None and music_dir is not None:
        music = asdict(plan.music) | {"sha256": hash_file(music_dir / plan.music.file)}
    report = {
        "format": FORMAT,
        "bundle": plan.bundle,
        "rendered_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "plan_sha256": hash_file(plan_file),
        "ffmpeg": _run([ffmpeg, "-version"]).stdout.splitlines()[0],
        "font": {"family": FONT_FAMILY, "file": font_file.name, "sha256": hash_file(font_file)},
        "sources": [
            {"file": name, "sha256": hash_file(sources / name), **asdict(facts[name])}
            for name in sorted(facts)
        ],
        "music": music,
        "check": checked,
        "outputs": {name: hash_file(folder / name) for name in outputs},
    }
    (folder / "render.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def render(
    plan: Plan,
    plan_file: Path,
    sources: Path,
    music_dir: Path | None,
    out: Path,
    *,
    ffmpeg: str,
    ffprobe: str,
    font_file: Path,
) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out}가 이미 있다. 결과는 덮어쓰지 않는다")
    facts = {name: probe(ffprobe, sources / name) for name in {cut.source for cut in plan.cuts}}
    out.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=".render-", dir=out.parent))
    try:
        report = _build(plan, plan_file, sources, music_dir, facts, folder, ffmpeg, ffprobe,
                        font_file)  # fmt: skip
        folder.rename(out)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return report

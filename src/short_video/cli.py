"""``pipeline-video measure|render|gif|stills|cover``: the container side of the short-video tools.

Runs inside the ``short-video`` image with the bundle's ``source/`` mounted
read-only. Success prints the result folder; failure prints one JSON line with
``failure_domain`` and ``diagnosis_confidence`` and exits 1.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from short_video.cover import cover, parse_marks, parse_stills, take_stills
from short_video.failure import DiagnosisConfidence, FailureDomain
from short_video.font import FontError, load_font
from short_video.gif import make_gif, parse_cut
from short_video.measure import MeasureError, measure_bundle
from short_video.plan import load_plan
from short_video.render import FONT_FAMILY, RenderError, render

__all__ = ["main"]

FONT_FILE = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")


def _failure(error: Exception) -> tuple[FailureDomain, DiagnosisConfidence]:
    if isinstance(error, MeasureError):
        # A clip that will not decode may still be on its way up from the phone.
        return FailureDomain.INPUT_DATA, DiagnosisConfidence.PROBABLE
    if isinstance(error, (ValueError, FileExistsError)):
        return FailureDomain.INPUT_DATA, DiagnosisConfidence.CONFIRMED
    if isinstance(error, RenderError):
        return FailureDomain.ADAPTER_DEFECT, DiagnosisConfidence.UNKNOWN
    return FailureDomain.ENVIRONMENT_DRIFT, DiagnosisConfidence.UNKNOWN


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pipeline-video", description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--font", type=Path, default=FONT_FILE)
    commands = parser.add_subparsers(dest="command", required=True)
    measure = commands.add_parser("measure", help="원본마다 측정·접촉 시트·프록시")
    measure.add_argument("--bundle", required=True)
    measure.add_argument("--source", type=Path, required=True)
    measure.add_argument("--out", type=Path, required=True)
    draw = commands.add_parser("render", help="short-video-plan/3 → 게시 묶음")
    draw.add_argument("--plan", type=Path, required=True)
    draw.add_argument("--source", type=Path, required=True)
    draw.add_argument("--music", type=Path)
    draw.add_argument("--out", type=Path, required=True)
    loop = commands.add_parser("gif", help="원본 한 조각 → 반복 GIF(short-video-gif/1)")
    loop.add_argument("--source", type=Path, required=True)
    loop.add_argument("--clip", required=True)
    loop.add_argument("--start", type=float, required=True)
    loop.add_argument("--end", type=float, required=True)
    loop.add_argument("--width", type=int, default=600)
    loop.add_argument("--fps", type=int, default=10)
    loop.add_argument("--out", type=Path, required=True)
    stills = commands.add_parser("stills", help="물어볼 그림 꺼내기(face-stills/1)")
    stills.add_argument("--request", type=Path, required=True)
    stills.add_argument("--source", type=Path, required=True)
    stills.add_argument("--out", type=Path, required=True)
    hide = commands.add_parser("cover", help="표시한 자리에 블러(face-cover/2)")
    hide.add_argument("--marks", type=Path, required=True)
    hide.add_argument("--source", type=Path, required=True)
    hide.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "measure":
            measure_bundle(args.ffmpeg, args.ffprobe, args.source, args.out, args.bundle)
        elif args.command == "gif":
            cut = parse_cut(args.clip, args.start, args.end, args.width, args.fps)
            make_gif(cut, args.source, args.out, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
        elif args.command == "stills":
            wanted = parse_stills(json.loads(args.request.read_text(encoding="utf-8")))
            take_stills(wanted, args.source, args.out, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
        elif args.command == "cover":
            marks = parse_marks(json.loads(args.marks.read_text(encoding="utf-8")))
            cover(marks, args.source, args.out, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
        else:
            font = load_font(args.font, f"{FONT_FAMILY} Bold")
            plan = load_plan(args.plan, sources=args.source, music_dir=args.music, font=font)
            render(
                plan, args.plan, args.source, args.music, args.out,
                ffmpeg=args.ffmpeg, ffprobe=args.ffprobe, font_file=args.font,
            )  # fmt: skip
    except (ValueError, FontError, OSError, MeasureError, RenderError) as error:
        domain, confidence = _failure(error)
        print(
            json.dumps(
                {"failure_domain": domain, "diagnosis_confidence": confidence, "error": str(error)},
                ensure_ascii=False,
            )
        )
        return 1
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

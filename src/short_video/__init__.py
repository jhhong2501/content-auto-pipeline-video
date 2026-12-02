"""Short videos from phone clips: measure the sources, render a plan, check the result.

Everything here runs inside the ``short-video`` container (FFmpeg, Noto Sans CJK,
no network, sources read-only). Getting the clips from Google Drive and the result
back is the Windows side, ``windows_worker.ops.video_drive``. The plan format, folder
layout and commands are in ``docs/reference/short-video-tools.md``.
"""

__all__: list[str] = []

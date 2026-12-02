"""Standalone baseline for the video core."""

import json
from pathlib import Path

import pytest

from short_video import cli, failure
from short_video import hashing as video_hashing
from short_video.measure import MeasureError
from short_video.plan import parse_plan
from short_video.render import RenderError


def test_plan_validation_contract() -> None:
    document = {
        "format": "short-video-plan/3",
        "bundle": "contract",
        "cuts": [
            {"source": "a.mp4", "start": 0, "end": 3},
            {"source": "b.mp4", "start": 1, "end": 4, "transition": "dissolve"},
        ],
        "post_text": "게시 문구",
    }
    plan = parse_plan(document)
    assert plan.bundle == "contract"
    assert plan.duration == pytest.approx(5.7)
    assert (plan.canvas.width, plan.canvas.height) == (1080, 1920)
    assert [cut.source for cut in plan.cuts] == ["a.mp4", "b.mp4"]
    assert plan.captions == ()
    assert plan.post_text == "게시 문구"
    with pytest.raises(ValueError, match=r"^format: short-video-plan/3이어야 한다$"):
        parse_plan(document | {"format": "short-video-plan/2"})


def test_artifact_hashes_match_fixed_digest(tmp_path: Path) -> None:
    artifact = tmp_path / "artifact.bin"
    artifact.write_bytes(bytes(range(256)) * 4097)
    expected = "dd7e5c49d123e860c8bb7016bada722b5d0baa37ef8b19d5e270cf2a3000c31d"
    assert video_hashing.hash_file(artifact) == expected
    assert video_hashing.sha256_file(artifact) == expected


def test_video_failure_codes_match_fixed_values() -> None:
    assert {code.value for code in failure.FailureDomain} == {
        "ADAPTER_DEFECT",
        "ENVIRONMENT_DRIFT",
        "INPUT_DATA",
    }
    assert {code.value for code in failure.DiagnosisConfidence} == {
        "CONFIRMED",
        "PROBABLE",
        "UNKNOWN",
    }


@pytest.fixture
def measure_args(tmp_path: Path) -> list[str]:
    return [
        "measure",
        "--bundle",
        "contract",
        "--source",
        str(tmp_path),
        "--out",
        str(tmp_path / "out"),
    ]


@pytest.mark.parametrize(
    ("error", "domain", "confidence"),
    [
        (MeasureError("a.mp4", "읽기 실패"), "INPUT_DATA", "PROBABLE"),
        (ValueError("잘못된 입력"), "INPUT_DATA", "CONFIRMED"),
        (FileExistsError("이미 있는 결과"), "INPUT_DATA", "CONFIRMED"),
        (RenderError("결과 검사 실패"), "ADAPTER_DEFECT", "UNKNOWN"),
        (FileNotFoundError("실행 파일 없음"), "ENVIRONMENT_DRIFT", "UNKNOWN"),
    ],
)
def test_cli_failure_json_and_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    measure_args: list[str],
    error: Exception,
    domain: str,
    confidence: str,
) -> None:
    def fail(*args: object) -> None:
        raise error

    monkeypatch.setattr(cli, "measure_bundle", fail)
    assert cli.main(measure_args) == 1
    output = capsys.readouterr()
    assert output.err == ""
    assert len(output.out.splitlines()) == 1
    assert json.loads(output.out) == {
        "failure_domain": domain,
        "diagnosis_confidence": confidence,
        "error": str(error),
    }


def test_cli_success_prints_output_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    measure_args: list[str],
) -> None:
    monkeypatch.setattr(cli, "measure_bundle", lambda *args: {})
    assert cli.main(measure_args) == 0
    output = capsys.readouterr()
    assert output.out == measure_args[-1] + "\n"
    assert output.err == ""


def test_cli_usage_error_exits_two(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["measure"])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "usage: pipeline-video measure" in output.err

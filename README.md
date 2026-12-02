# short-video

휴대전화 영상의 측정, 편집 계획 검증과 렌더링, GIF 생성, 프레임 추출, 얼굴 블러를
담당하는 Python 3.12 이상용 패키지다. 콘솔 명령은 `short-video`이며 하위 명령은
`measure`, `render`, `gif`, `stills`, `cover`다.

## content-auto-pipeline에서 사용

- Windows 실행기는 배포된 `short-video` 버전을 호스트 의존성으로 고정하고
  `short_video`에서 계획 검증과 FFmpeg 명령 구성에 필요한 함수를 가져온다.
- 영상 작업은 같은 버전의 Docker 이미지에서 실행한다. 이미지에 FFmpeg,
  FFprobe, Noto Sans CJK가 들어 있다. 원본 `source/`는 읽기 전용으로,
  결과를 쓸 폴더는 UID 10001 사용자가 쓸 수 있게 마운트한다.
  호스트에서 CLI로 영상 작업을 직접 실행할 때는 FFmpeg와 FFprobe를 설치하고,
  자막 렌더에는 `--font`로 Noto Sans CJK Bold 파일 경로를 지정한다.

## 시험과 빌드

```sh
uv sync
uv run pytest -q
uv run ruff check
uv run mypy src
uv build
docker build -t short-video:0.0.1 .
docker run --rm short-video:0.0.1 --help
```

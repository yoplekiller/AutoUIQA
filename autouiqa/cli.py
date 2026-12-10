"""AutoUI QA CLI (Phase 1-1, 2026-12-10).

지금 있는 명령:
  python -m autouiqa init <폴더>        예시 설정 파일 만들기(이미 있으면 덮어쓰지 않음)
  python -m autouiqa validate <config>  설정 검증 + 요약 출력

화면 수집·검증(run)은 Phase 1-2 이후 — 아직 없다.
"""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from autouiqa import __version__
from autouiqa.config import load_config

SAMPLE_CONFIG = """\
# AutoUI QA 프로젝트 설정 예시 — 값은 바꿔서 쓰세요. 비밀번호·토큰은 여기에 쓰지 말고 환경변수 이름만.
name: sample
base_url: http://localhost:5173
browsers: [chromium]
# viewports를 생략하면 320/360/375/390/412/768/1024/1280/1920 기본 목록을 씁니다.
viewports:
  - {name: mobile, width: 390, height: 844, is_mobile: true}
  - {name: desktop, width: 1280, height: 800}
screens:
  - id: home
    name: 홈
    url: /
    spec_refs: ["2. 화면 흐름"]
masks:
  - {selector: "[data-testid=current-time]", reason: 현재 시간}
dictionary: [오늘뭐입지]
safety:
  allowed_domains: [localhost]
ai:
  enabled: false
sources:
  spec_files: []
"""


def _cmd_init(args) -> int:
    target = Path(args.directory) / "config.yaml"
    if target.exists():
        print(f"[중단] 이미 있습니다: {target} (덮어쓰지 않음)")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(SAMPLE_CONFIG, encoding="utf-8")
    print(f"예시 설정을 만들었습니다: {target}")
    return 0


def _cmd_validate(args) -> int:
    try:
        config = load_config(args.config)
    except FileNotFoundError:
        print(f"[오류] 설정 파일이 없습니다: {args.config}")
        return 2
    except ValidationError as e:
        print(f"[오류] 설정 검증 실패 ({e.error_count()}건)")
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"]) or "(전체)"
            print(f"  - {loc}: {err['msg']}")
        return 1
    print(f"설정 OK: {config.name}")
    print(f"  base_url: {config.base_url}  허용 도메인: {', '.join(config.safety.allowed_domains)}")
    print(f"  브라우저: {', '.join(config.browsers)}  viewport: {', '.join(v.name for v in config.viewports)}")
    print(f"  화면 {len(config.screens)}개: {', '.join(s.id for s in config.screens)}")
    print(f"  AI: {'사용' if config.ai.enabled else '사용 안 함'}  마스크 {len(config.masks)}개")
    missing = [str(p) for p in config.sources.spec_files if not p.exists()]
    if missing:
        print(f"  [경고] 없는 기획서 파일: {', '.join(missing)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure") and (sys.stdout.encoding or "").lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="autouiqa", description="AutoUI QA — 기획·디자인 근거 기반 UI 검증 (개발 중)")
    parser.add_argument("--version", action="version", version=f"autouiqa {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser("init", help="예시 설정 파일 만들기")
    p_init.add_argument("directory")
    p_init.set_defaults(func=_cmd_init)
    p_val = sub.add_parser("validate", help="설정 파일 검증")
    p_val.add_argument("config")
    p_val.set_defaults(func=_cmd_validate)
    args = parser.parse_args(argv)
    return args.func(args)

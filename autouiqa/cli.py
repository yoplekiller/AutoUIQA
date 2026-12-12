"""AutoUI QA CLI (Phase 1-1, 2026-12-10).

지금 있는 명령:
  python -m autouiqa init <폴더>        예시 설정 파일 만들기(이미 있으면 덮어쓰지 않음)
  python -m autouiqa validate <config>  설정 검증 + 요약 출력

  python -m autouiqa collect <config> [--browser ..] [--viewport ..] [--screen ..] [--out runs]
                                        화면 수집(스크린샷 + DOM 요소 + 콘솔·네트워크 오류)
  python -m autouiqa check <config> <run 폴더>   수집 결과에 규칙 검사 → <run 폴더>/checks.json
  python -m autouiqa report <run 폴더>            결함 묶음·증빙 이미지·report.html·defects.json
  python -m autouiqa run <config>                collect + check + report
  python -m autouiqa figma-snapshot <config> --out <json>
                                        Figma REST(환경변수 FIGMA_TOKEN)로 디자인 스냅샷 저장 — 외부 호출
"""

import argparse
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from autouiqa import __version__
from autouiqa.config import load_config

SAMPLE_CONFIG = """\
# AutoUI QA 프로젝트 설정 예시 — 값은 바꿔서 쓰세요. 비밀번호·토큰은 여기에 쓰지 말고 환경변수 이름만(value_env).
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
  # - id: empty-error            # 상태가 필요한 화면은 steps로 (결제·삭제 등 상태 변경 버튼은 자동 차단)
  #   name: 빈 이름 오류
  #   url: /
  #   spec_quotes: ["이름을 입력해주세요."]
  #   steps:
  #     - {action: click, role: button, name: 추가}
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
    except yaml.YAMLError as e:
        print(f"[오류] YAML 형식 오류: {str(e).splitlines()[0]}")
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


def _cmd_collect(args) -> int:
    from autouiqa.collect.browser import collect
    try:
        config = load_config(args.config)
    except (FileNotFoundError, ValidationError) as e:
        print(f"[오류] 설정을 읽을 수 없습니다 — 먼저 validate로 확인하세요: {type(e).__name__}")
        return 2
    out_dir, manifest = collect(config, Path(args.out), config_path=Path(args.config),
                                browsers=args.browser, viewports=args.viewport, screens=args.screen)
    print(f"수집 완료: {out_dir}  {manifest.counts}  {manifest.duration_sec}초")
    print("  ※ 모바일·WebKit은 Playwright 에뮬레이션 결과입니다(실기기·실제 Safari 아님).")
    return 0 if not manifest.counts.get("FAILED") else 1


def _load_or_report(path):
    try:
        return load_config(path)
    except (FileNotFoundError, ValidationError, yaml.YAMLError) as e:
        print(f"[오류] 설정을 읽을 수 없습니다 — 먼저 validate로 확인하세요: {type(e).__name__}")
        return None


def _cmd_check(args) -> int:
    from autouiqa.checks.engine import dump_summary, run_checks
    config = _load_or_report(args.config)
    if config is None:
        return 2
    run_dir = Path(args.run_dir)
    if not (run_dir / "run.json").exists():
        print(f"[오류] 수집 결과가 아닙니다(run.json 없음): {run_dir}")
        return 2
    report = run_checks(config, run_dir, Path(args.config))
    print(dump_summary(report))
    print(f"저장: {run_dir / 'checks.json'}")
    return 1 if report.counts.get("FAIL") else 0


def _cmd_report(args) -> int:
    from autouiqa.report.build import build_report
    run_dir = Path(args.run_dir)
    if not (run_dir / "checks.json").exists():
        print(f"[오류] checks.json이 없습니다 — 먼저 check를 실행하세요: {run_dir}")
        return 2
    out, defects = build_report(run_dir)
    _print_report(out, defects)
    return 0


def _print_report(out, defects):
    n = {k: sum(1 for d in defects if d.status == k) for k in ("FAIL", "SOURCE_CONFLICT", "REVIEW_REQUIRED")}
    print(f"리포트: {out}  (결함 {n['FAIL']}건 · 근거 충돌 {n['SOURCE_CONFLICT']}건 · 확인 필요 {n['REVIEW_REQUIRED']}건,"
          " 같은 결함은 1건으로 묶음)")


def _parse_mask(v: str) -> tuple[int, int, int, int]:
    parts = [int(float(x)) for x in v.split(",")]
    if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
        raise argparse.ArgumentTypeError("--mask는 x,y,너비,높이(오류 이미지 픽셀)")
    return tuple(parts)


def _cmd_analyze_image(args) -> int:
    from autouiqa.checks.engine import dump_summary
    from autouiqa.collect.image import ImageMeta
    from autouiqa.image_analysis import ImageJob, analyze_image, figma_node_from
    from autouiqa.ocr import OcrError, fake_ocr, windows_ocr
    steps = []
    if args.steps_file:
        steps = [ln.strip() for ln in Path(args.steps_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
    meta = ImageMeta(os=args.os, browser=args.browser, device=args.device, resolution=args.resolution,
                     environment=args.env, app_version=args.app_version, description=args.description,
                     steps=steps, preconditions=args.preconditions)
    job = ImageJob(image=Path(args.image), screen_id=args.screen_id, screen_name=args.screen_name,
                   baseline=Path(args.baseline) if args.baseline else None,
                   spec_files=[Path(p) for p in args.spec or []], spec_refs=args.spec_ref or [],
                   design_snapshot=Path(args.design) if args.design else None,
                   figma_node=figma_node_from(args.figma), css_width=args.css_width,
                   masks_px=args.mask or [], meta=meta)
    ocr = (lambda _p: fake_ocr(Path(args.ocr_json))) if args.ocr_json else windows_ocr
    base_ocr = (lambda _p: fake_ocr(Path(args.baseline_ocr_json))) if args.baseline_ocr_json else None
    try:
        run_dir, report = analyze_image(job, Path(args.out), ocr, baseline_ocr=base_ocr)
    except OcrError as e:
        print(f"[중단] {e}")
        return 2
    print(f"분석 완료: {run_dir}")
    print(dump_summary(report))
    if args.ai or args.ai_dry_run:
        from autouiqa.ai.image_review import ImageAIOptions, plan_image_ai, run_image_ai
        from autouiqa.ai.review import AIError
        opts = ImageAIOptions(provider=args.ai_provider, model=args.ai_model, allow_external=args.ai_allow_external,
                              max_calls=args.ai_max_calls, daily_cap_krw=args.ai_daily_cap_krw)
        p = plan_image_ai(run_dir, opts)
        print(f"  AI 계획: 대상 {p['targets']}건 · 최대 호출 {p['calls_max']}회 · 최대 추정 {p['est_cost_krw_max']}원 "
              f"(오늘 누적 {p['spent_today_krw']}원 / 상한 {p['daily_cap_krw']}원) · 보내는 것: {p['sends']}")
        if args.ai and not args.ai_dry_run:
            try:
                u = run_image_ai(run_dir, opts)
                print(f"  AI: 호출 {u['calls']}회 · 캐시 {u['cache_hits']}회 · 실패 {u['errors']}회 · 추정 {u['est_cost_krw']}원 "
                      f"({u['cost_note']}) — 판정은 바뀌지 않음")
            except AIError as e:
                print(f"  AI 사용 안 함: {e} — 규칙 결과만 씀")
    from autouiqa.report.image_report import finalize_image_report
    done = finalize_image_report(run_dir)
    _print_report(done["html"], done["defects"])
    files = [v for k, v in done["images"].items() if k != "note" and v]
    print(f"  표시 이미지: {', '.join(files) if files else done['images'].get('note')}")
    print("  ※ 글자는 OCR로 읽은 값입니다(오독 가능). 이미지로 확인할 수 없는 항목은 '해당 없음'으로 남깁니다.")
    return 1 if report.counts.get("FAIL") else 0


def _cmd_figma(args) -> int:
    from autouiqa.sources.figma_rest import FigmaError, fetch_snapshot
    config = _load_or_report(args.config)
    if config is None:
        return 2
    out = Path(args.out)
    if out.exists() and not args.overwrite:
        print(f"[중단] 이미 있습니다: {out} (--overwrite로 덮어쓰기)")
        return 1
    try:
        snap = fetch_snapshot(config)
    except FigmaError as e:
        print(f"[오류] {e}")
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(snap.model_dump_json(indent=1), encoding="utf-8")
    print(f"디자인 스냅샷 저장: {out}  프레임 {len(snap.frames)}개, 레이어 {sum(len(f.nodes) for f in snap.frames)}개")
    print("  설정의 sources.design_snapshot에 이 파일을 지정하세요.")
    return 0


def _cmd_approve(args) -> int:
    from autouiqa.checks.visual import ApproveError, approve
    config = _load_or_report(args.config)
    if config is None:
        return 2
    try:
        written = approve(config, Path(args.run_dir), screens=args.screen, overwrite=args.overwrite)
    except ApproveError as e:
        print(f"[중단] {e}")
        return 1
    print(f"기준 화면 승인: {len(written)}장 → {config.sources.baseline_dir}")
    print("  다음 실행부터 이 화면과 비교합니다(바뀐 영역은 확인 필요로 표시).")
    return 0


def _cmd_export(args) -> int:
    run_dir = Path(args.run_dir)
    if not (run_dir / "defects.json").exists():
        print("[중단] defects.json 없음 — 먼저 report(또는 run)를 실행하세요")
        return 2
    if not args.defectlens and not args.jira:
        print("[중단] --defectlens 또는 --jira 중 하나 이상 지정")
        return 2
    statuses = {"FAIL", "SOURCE_CONFLICT"} | ({"REVIEW_REQUIRED"} if args.include_review else set())
    if args.defectlens:
        from autouiqa.export.defectlens import export_defectlens
        dirs = export_defectlens(run_dir, Path(args.defectlens), statuses)
        print(f"DefectLens 형식: {len(dirs)}개 폴더 → {args.defectlens}")
    if args.jira:
        from autouiqa.export.jira import export_jira
        try:
            md, csv_path, n = export_jira(run_dir, Path(args.jira), statuses)
        except FileExistsError as e:
            print(f"[중단] {e}")
            return 1
        print(f"Jira 초안 {n}건: {md}, {csv_path} (Jira에는 보내지 않음)")
    return 0


def _cmd_login(args) -> int:
    from autouiqa.collect.login import LoginError, save_login
    config = _load_or_report(args.config)
    if config is None:
        return 2
    try:
        info = save_login(config, url=args.url, browser=args.browser, overwrite=args.overwrite)
    except LoginError as e:
        print(f"[중단] {e}")
        return 1
    print(f"로그인 세션 저장: {info['path']} (쿠키 {info['cookies']}개, 도메인 {', '.join(info['domains']) or '-'})")
    if info["earliest_expiry"]:
        print(f"  가장 먼저 만료되는 쿠키: {info['earliest_expiry']} — 지나면 다시 login")
    print("  이 파일은 비밀번호와 같습니다. 공유·커밋하지 마세요.")
    return 0


def _cmd_ai_review(args) -> int:
    from autouiqa.ai.review import AIError, plan, run_ai_review
    from autouiqa.models import CheckReport
    from autouiqa.report.build import build_report
    config = _load_or_report(args.config)
    if config is None:
        return 2
    run_dir = Path(args.run_dir)
    if not (run_dir / "checks.json").exists():
        print("[중단] checks.json 없음 — 먼저 check(또는 run)")
        return 2
    report = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    p = plan(config, report, args.check)
    print(f"AI 보조 계획: 확인 필요 묶음 {p['targets']}개 중 {p['calls']}개 호출" +
          (f" (상한으로 {p['skipped_by_limit']}개 제외)" if p['skipped_by_limit'] else "") +
          f", 제공자 {p['provider']}/{p['model'] or '-'}, 추정 비용 약 {p['est_cost_krw']}원")
    print(f"  보내는 것: {p['sends']}")
    if args.dry_run:
        print("  --dry-run: 호출하지 않았습니다.")
        return 0
    try:
        usage = run_ai_review(config, run_dir, checks=args.check)
    except AIError as e:
        print(f"[중단] {e}")
        return 1
    build_report(run_dir)
    cost = f"{usage['cost_krw']}원" if usage["cost_krw"] is not None else usage["cost_note"]
    if usage.get("with_design"):
        print(f"  그중 {usage['with_design']}회는 Figma 시안 | 실제 화면을 나란히 보냄")
    print(f"AI 보조 완료: 호출 {usage['calls']}회(오류 {usage['errors']}), 토큰 입력 {usage['input_tokens']}·출력 {usage['output_tokens']}, 비용 {cost}")
    print(f"  의견 분포: {usage['verdicts']} — 판정은 바꾸지 않았고 리포트 근거에 'AI 참고 의견'으로만 붙음")
    return 0


def _cmd_collect_android(args) -> int:
    from autouiqa.collect.android import AndroidError, collect_android
    config = _load_or_report(args.config)
    if config is None:
        return 2
    try:
        run_dir, cap = collect_android(config, args.screen, Path(args.out),
                                       Path(args.run) if args.run else None, serial=args.serial,
                                       config_path=Path(args.config))
    except AndroidError as e:
        print(f"[중단] {e}")
        return 1
    kind = "에뮬레이터" if cap.emulated else "실기기"
    if cap.status != "OK":
        print(f"[{cap.status}] {cap.reason}")
    print(f"Android 수집: {run_dir}  화면 {cap.screen_id} · {cap.browser_version} ({kind}) · "
          f"{cap.viewport.width}×{cap.viewport.height}dp · 요소 {len(cap.elements)}개 · 앱 {cap.url}")
    for st in cap.steps:
        print(f"  누름: '{st.target}' — {st.detail}")
    print("  " + ("설정한 팝업 버튼 외에는" if cap.steps else "화면을") + " 누르지 않고 지금 상태만 찍었습니다. 다른 화면은 기기에서 띄운 뒤 --run으로 같은 실행에 추가,")
    print(f"  끝나면: python -m autouiqa check {args.config} {run_dir} && python -m autouiqa report {run_dir}")
    return 0


def _cmd_run(args) -> int:
    from autouiqa.checks.engine import dump_summary, run_checks
    from autouiqa.collect.browser import collect
    config = _load_or_report(args.config)
    if config is None:
        return 2
    out_dir, manifest = collect(config, Path(args.out), config_path=Path(args.config),
                                browsers=args.browser, viewports=args.viewport, screens=args.screen)
    print(f"수집 완료: {out_dir}  {manifest.counts}  {manifest.duration_sec}초")
    report = run_checks(config, out_dir, Path(args.config))
    print(dump_summary(report))
    from autouiqa.report.build import build_report
    html_path, defects = build_report(out_dir)
    _print_report(html_path, defects)
    print("  ※ 모바일·WebKit은 Playwright 에뮬레이션 결과입니다(실기기·실제 Safari 아님).")
    return 1 if report.counts.get("FAIL") else 0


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
    p_col = sub.add_parser("collect", help="화면 수집(스크린샷·DOM·콘솔/네트워크 오류)")
    p_col.add_argument("config")
    p_col.add_argument("--browser", action="append", help="여러 번 지정 가능. 생략하면 설정의 전체")
    p_col.add_argument("--viewport", action="append")
    p_col.add_argument("--screen", action="append")
    p_col.add_argument("--out", default="runs")
    p_col.set_defaults(func=_cmd_collect)
    p_chk = sub.add_parser("check", help="수집 결과에 규칙 검사")
    p_chk.add_argument("config")
    p_chk.add_argument("run_dir")
    p_chk.set_defaults(func=_cmd_check)
    p_rep = sub.add_parser("report", help="HTML·JSON 리포트 만들기")
    p_rep.add_argument("run_dir")
    p_rep.set_defaults(func=_cmd_report)
    p_run = sub.add_parser("run", help="수집 + 검사")
    p_run.add_argument("config")
    for a in ("--browser", "--viewport", "--screen"):
        p_run.add_argument(a, action="append")
    p_run.add_argument("--out", default="runs")
    p_run.set_defaults(func=_cmd_run)
    p_apr = sub.add_parser("approve", help="리포트를 확인한 수집 결과의 스크린샷을 기준 화면으로 승인")
    p_apr.add_argument("config")
    p_apr.add_argument("run_dir")
    p_apr.add_argument("--screen", action="append")
    p_apr.add_argument("--overwrite", action="store_true", help="기존 기준을 교체(기존 것은 _history로 이동)")
    p_apr.set_defaults(func=_cmd_approve)
    p_log = sub.add_parser("login", help="브라우저 창에서 직접 로그인 → 세션을 auth.storage_state 파일로 저장")
    p_log.add_argument("config")
    p_log.add_argument("--url", help="로그인 페이지(base_url 기준 경로 또는 전체 주소). 생략하면 base_url")
    p_log.add_argument("--browser", default="chromium", choices=["chromium", "firefox", "webkit"])
    p_log.add_argument("--overwrite", action="store_true")
    p_log.set_defaults(func=_cmd_login)
    p_ai = sub.add_parser("ai-review", help="확인 필요 결과에 AI 참고 의견 붙이기(기본 꺼짐, --dry-run으로 비용 먼저)")
    p_ai.add_argument("config")
    p_ai.add_argument("run_dir")
    p_ai.add_argument("--dry-run", action="store_true", help="호출하지 않고 호출 수·추정 비용·보내는 내용만 표시")
    p_ai.add_argument("--check", action="append", help="이 검사 결과만(여러 번 가능, 예: --check VISUAL-DIFF)")
    p_ai.set_defaults(func=_cmd_ai_review)
    p_and = sub.add_parser("collect-android", help="연결된 Android 기기·에뮬레이터의 지금 화면을 수집(설정한 팝업 닫기 버튼 외에는 누르지 않음)")
    p_and.add_argument("config")
    p_and.add_argument("--screen", required=True, help="설정의 화면 id(기획서 절 연결용)")
    p_and.add_argument("--out", default="runs")
    p_and.add_argument("--run", help="기존 실행 폴더에 추가")
    p_and.add_argument("--serial", help="기기가 여러 대면 adb serial")
    p_and.set_defaults(func=_cmd_collect_android)
    p_exp = sub.add_parser("export", help="결함을 DefectLens 형식 폴더·Jira 초안(Markdown/CSV)으로 내보내기(외부 호출 없음)")
    p_exp.add_argument("run_dir")
    p_exp.add_argument("--defectlens", help="DefectLens 형식 폴더를 만들 곳")
    p_exp.add_argument("--jira", help="Jira 초안 Markdown·CSV를 만들 곳")
    p_exp.add_argument("--include-review", action="store_true", help="확인 필요도 포함(기본은 결함·근거 충돌만)")
    p_exp.set_defaults(func=_cmd_export)
    p_img = sub.add_parser("analyze-image", help="사람이 캡처한 오류 이미지를 기획서·Figma·정상 이미지와 비교(외부 전송 없음)")
    p_img.add_argument("image", help="오류 화면 이미지(PNG·JPG·JPEG)")
    p_img.add_argument("--baseline", help="정상 화면 이미지")
    p_img.add_argument("--spec", action="append", help="기획서 파일(여러 번 가능)")
    p_img.add_argument("--spec-ref", action="append", help="검사할 기획서 절(예: '2. 화면 흐름')")
    p_img.add_argument("--design", help="Figma 스냅샷 JSON(figma-snapshot 또는 MCP로 저장한 것)")
    p_img.add_argument("--figma", help="Figma URL(node-id 포함) 또는 프레임 id(8:162)")
    p_img.add_argument("--css-width", type=float, help="화면의 CSS 폭(px). 없으면 시안 폭, 그것도 없으면 이미지 폭")
    p_img.add_argument("--mask", action="append", type=_parse_mask, help="가릴 영역 x,y,너비,높이(이미지 픽셀, 개인정보 등)")
    p_img.add_argument("--screen-id", default="image")
    p_img.add_argument("--screen-name", default="오류 이미지")
    for opt, h in [("--os", "OS·버전"), ("--browser", "브라우저·버전"), ("--device", "기기명"), ("--resolution", "화면 해상도"),
                   ("--env", "테스트 환경(dev/stage/prod 등)"), ("--app-version", "앱·빌드 버전"),
                   ("--description", "오류 설명"), ("--preconditions", "사전 조건")]:
        p_img.add_argument(opt, help=f"{h} — 없으면 리포트에 '미확인'")
    p_img.add_argument("--ai", action="store_true", help="확인 필요 항목에 AI 참고 의견(기본 꺼짐, 판정은 안 바뀜)")
    p_img.add_argument("--ai-dry-run", action="store_true", help="AI 호출 수·추정 비용만 보여 주고 호출 안 함")
    p_img.add_argument("--ai-provider", choices=["mock", "gemini"], default="mock")
    p_img.add_argument("--ai-model", help="gemini 모델명(필수)")
    p_img.add_argument("--ai-allow-external", action="store_true", help="외부 AI로 잘라낸 이미지 전송을 허용(gemini 필수)")
    p_img.add_argument("--ai-max-calls", type=int, default=5, help="분석 1회당 최대 호출 수(기본 5)")
    p_img.add_argument("--ai-daily-cap-krw", type=float, default=100.0, help="하루 추정 비용 상한(원, 기본 100)")
    p_img.add_argument("--steps-file", help="재현 절차(한 줄에 한 단계). 없으면 재현 절차를 만들지 않음")
    p_img.add_argument("--ocr-json", help=argparse.SUPPRESS)  # 시험용: OCR 대신 JSON
    p_img.add_argument("--baseline-ocr-json", help=argparse.SUPPRESS)
    p_img.add_argument("--out", default="runs")
    p_img.set_defaults(func=_cmd_analyze_image)
    p_fig = sub.add_parser("figma-snapshot", help="Figma REST로 디자인 스냅샷 저장(FIGMA_TOKEN 필요)")
    p_fig.add_argument("config")
    p_fig.add_argument("--out", required=True)
    p_fig.add_argument("--overwrite", action="store_true")
    p_fig.set_defaults(func=_cmd_figma)
    args = parser.parse_args(argv)
    return args.func(args)

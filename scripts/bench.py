"""결함 주입 벤치마크 실행 (Phase 1-6).

    python scripts/bench.py <apps.yaml> --out <폴더> [--browser chromium --browser webkit]

apps.yaml (로컬 경로라 레포에 넣지 않음):
    apps:
      - name: meogeun-mankeum
        dist: C:/.../meogeun-mankeum/dist     # 정적 빌드 폴더 — 127.0.0.1에서 띄움(앱 파일은 읽기만)
        port: 8771
        config: C:/.../mgmk.yaml             # 그 앱의 AutoUI 설정(base_url이 위 port)

결과: <out>/bench.json, <out>/bench.md (주입 종류별 적용·검출·부수 결과).
외부 네트워크·유료 API 없음.
"""

import argparse
import functools
import http.server
import json
import sys
import threading
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autouiqa.bench import INJECTIONS, Score, clean_index, score_capture, spec_text_js  # noqa: E402
from autouiqa.checks.engine import run_checks  # noqa: E402
from autouiqa.checks.spec_text import extract_quotes  # noqa: E402
from autouiqa.checks.visual import approve  # noqa: E402
from autouiqa.collect.browser import collect  # noqa: E402
from autouiqa.config import load_config  # noqa: E402
from autouiqa.models import Capture  # noqa: E402


def _serve(directory: str, port: int):
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=directory)
    h.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _quotes(cfg, screen) -> list[str]:
    if not screen.spec_refs or not cfg.sources.spec_files:
        return []
    qs, _ = extract_quotes(cfg.sources.spec_files, screen.spec_refs)
    texts = [q.text for q in qs if "{" not in q.text]
    return [t for t in texts if t in screen.spec_quotes] if screen.spec_quotes else texts


def _cfg_for(cfg, out: Path, browsers, disabled: list[str]):
    data = cfg.model_dump()
    data["browsers"] = browsers
    data["viewports"] = [{"name": "390", "width": 390, "height": 844, "is_mobile": True}]
    for sc in data["screens"]:
        sc["viewports"] = []
    data["sources"]["baseline_dir"] = str(out / "base")
    data["checks"]["disabled"] = sorted(set(data["checks"]["disabled"]) | set(disabled))
    return type(cfg).model_validate(data)


def _by_capture(report):
    out = {}
    for r in report.results:
        out.setdefault(r.capture, []).append(r)
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("apps")
    ap.add_argument("--out", required=True)
    ap.add_argument("--browser", action="append")
    args = ap.parse_args()
    browsers = args.browser or ["chromium"]
    root = Path(args.out)
    root.mkdir(parents=True, exist_ok=False)
    apps = yaml.safe_load(Path(args.apps).read_text(encoding="utf-8"))["apps"]
    t0 = time.perf_counter()
    totals = {i.name: Score() for i in INJECTIONS}
    clean_summary = {}
    for app in apps:
        srv = _serve(app["dist"], app["port"])
        try:
            base_cfg = load_config(Path(app["config"]))
            out = root / app["name"]
            cfg = _cfg_for(base_cfg, out, browsers, [])
            clean_dir, _ = collect(cfg, out, run_id="clean")
            approve(cfg, clean_dir)
            cfg_novis = _cfg_for(base_cfg, out, browsers, ["VISUAL"])
            clean_rep = run_checks(cfg_novis, clean_dir)
            clean = clean_index(clean_rep.results)
            clean_summary[app["name"]] = {
                "captures": len({r.capture for r in clean_rep.results}),
                "fail_by_check": _count(clean_rep.results, "FAIL"),
                "review_by_check": _count(clean_rep.results, "REVIEW_REQUIRED"),
            }
            for inj in INJECTIONS:
                js = {}
                for sc in cfg.screens:
                    if inj.needs_quote:
                        qs = _quotes(cfg, sc)
                        if qs:
                            js[sc.id] = [spec_text_js(qs)]
                    else:
                        js[sc.id] = [inj.js]
                if not js:
                    continue
                run_cfg = cfg if inj.needs_baseline else cfg_novis
                screens = list(js)
                rd, _ = collect(run_cfg, out, run_id=f"inj-{inj.name}", screens=screens, pre_capture_js=js)
                rep = run_checks(run_cfg, rd)
                per = _by_capture(rep)
                for rel in sorted(per):
                    cap = Capture.model_validate_json((rd / rel).read_text(encoding="utf-8"))
                    if cap.shared_from:
                        continue
                    score_capture(inj, cap, per[rel], clean, totals[inj.name])
        finally:
            srv.shutdown()
            srv.server_close()

    result = {"browsers": browsers, "viewport": "390 모바일 에뮬레이션", "apps": [a["name"] for a in apps],
              "duration_sec": round(time.perf_counter() - t0, 1), "clean": clean_summary,
              "injections": {i.name: {"description": i.description, "expect": sorted(i.expect),
                                      **{k: v for k, v in totals[i.name].__dict__.items()}} for i in INJECTIONS}}
    (root / "bench.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (root / "bench.md").write_text(_markdown(result), encoding="utf-8")
    print(_markdown(result))
    return 0


def _count(results, status):
    c = {}
    for r in results:
        if r.status == status:
            c[r.check_id] = c.get(r.check_id, 0) + 1
    return c


def _markdown(res) -> str:
    lines = [f"앱 {', '.join(res['apps'])} · 브라우저 {', '.join(res['browsers'])} · {res['viewport']} · {res['duration_sec']}초", "",
             "| 주입 결함 | 기대 검사 | 적용 | 검출 | 검출률 | 부수 결과 | 놓친 곳 |", "|---|---|---|---|---|---|---|"]
    for name, v in res["injections"].items():
        rate = f"{v['detected'] / v['applied']:.0%}" if v["applied"] else "-"
        miss = "; ".join(v["misses"][:3]) or "-"
        lines.append(f"| {name} — {v['description']} | {', '.join(v['expect'])} | {v['applied']}" +
                     (f" (+적용 안 됨 {v['not_applied']})" if v['not_applied'] else "") + " " +
                     f"| {v['detected']} | {rate} | {v['side_effects']} | {miss} |")
    lines += ["", "정상 화면(주입 전) 판정 — 검사별 개별 결과 수:"]
    for app, c in res["clean"].items():
        lines.append(f"- {app} ({c['captures']} capture): FAIL {c['fail_by_check'] or 0}, 확인 필요 {c['review_by_check'] or 0}")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())

"""오류 이미지 벤치마크 (Phase 7) — 엔진·정답 분리, 주입기·채점기 동작. 네트워크·OCR 없이."""

import ast
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def test_engine_never_imports_benchmark_or_truth():
    for p in (ROOT / "autouiqa").rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                assert not any(m.startswith("benchmarks") for m in mods), p
        assert "truth.json" not in p.read_text(encoding="utf-8"), p


def test_runner_passes_only_inputs_to_engine():
    src = (ROOT / "benchmarks/image_dataset/run_benchmark.py").read_text(encoding="utf-8")
    body = src[src.index("def run_case"):src.index("def _iou")]
    assert 't["defects"]' not in body and "expected_verdict" not in body and 'inp = t["inputs"]' in body


def test_injection_truth_box_is_changed_pixels():
    from benchmarks.image_dataset.make_dataset import changed_bbox, recolor, typo
    a = np.full((40, 80, 3), 255, np.uint8)
    a[10:20, 10:40] = (51, 61, 75)
    before = a.copy()
    assert recolor(a, (8, 8, 42, 22), (192, 57, 43))
    assert changed_bbox(before, a) == {"x": 10, "y": 10, "width": 30, "height": 10}
    assert typo("총 주문 금액", __import__("random").Random(1)) != "총 주문 금액"
    assert typo("ABC", __import__("random").Random(1)) is None


def test_scorer_counts_review_separately_and_matches_location(tmp_path):
    from benchmarks.image_dataset import run_benchmark as rb
    ds, rd = tmp_path / "ds", tmp_path / "runs" / "S1"
    (ds / "cases" / "S1").mkdir(parents=True)
    rd.mkdir(parents=True)
    truth = {"id": "S1", "category": "single", "group": "holdout", "defect_present": True, "expected_verdict": "DEFECT",
             "inputs": {}, "defects": [{"type": "text_typo", "bbox": {"x": 10, "y": 10, "width": 40, "height": 12},
                                        "expected": "금액", "actual": "근액"}]}
    (ds / "cases" / "S1" / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
    from autouiqa.models import Capture, CheckReport, ViewportInfo
    cap = Capture(screen_id="s", screen_name="s", url="/", browser="image", platform="미확인", emulated=False,
                  viewport=ViewportInfo(name="image", width=100, height=100, device_scale_factor=1, is_mobile=False),
                  status="OK", started_at="t", duration_sec=0)
    (rd / "capture.json").write_text(cap.model_dump_json(), encoding="utf-8")
    (rd / "checks.json").write_text(CheckReport(run_id="S1", created_at="t", config_sha256="x", config_matches_run=True, tool_version="t",
                                                disabled_checks=[], counts={}, results=[]).model_dump_json(),
                                    encoding="utf-8")
    d = {"defect_id": "D-001", "status": "REVIEW_REQUIRED", "check_id": "DESIGN-TEXT", "title": "t", "expected": "금액",
         "evidence": [], "repro": [], "occurrences": [{"actual": "근액"}],
         "location": {"places": [{"bbox_css": {"x": 11, "y": 10, "width": 38, "height": 12}}]}}
    (rd / "defects.json").write_text(json.dumps({"defects": [d]}), encoding="utf-8")
    res = rb.score(ds, {"S1": {"run_dir": str(rd), "sec": 1.0}})
    a = res["image_level"]["all"]
    assert a["confirmed"]["FN"] == 1 and a["with_review"]["TP"] == 1 and a["review_only"] == 1  # 확인 필요는 따로
    assert res["location"]["iou_ge_0_75"] == 1 and res["defect_level"]["text_typo"]["found_any"] == 1
    assert res["report_quality"]["typo_actual_ok"] == 1 and res["report_quality"]["typo_expected_ok"] == 1

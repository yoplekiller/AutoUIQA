"""오류 이미지 분석 벤치마크 실행·채점 (Defect Image Analysis Phase 7, 2026-12-11).

1) 실행: 케이스마다 truth.json의 `inputs`(사람이 줄 수 있는 것: 이미지·정상 이미지·시안·기획서·마스크·폭)만 엔진에 넘긴다.
   정답(defects·expected_verdict)은 엔진에 넘기지 않는다.
2) 채점: 엔진 결과(checks.json·defects.json)와 정답을 비교한다. REVIEW·BLOCKED를 빼지 않고 따로 센다.

판정 기준(이미지 단위)
- 확정 양성: 결함(FAIL) 또는 근거 충돌이 1건 이상
- 의심 포함 양성: FAIL·근거 충돌·확인 필요 중 1건 이상
- 판정 불가: 입력 이미지 BLOCKED
결함 단위: 정답 상자마다 엔진이 표시한 위치(defects.json location.places)와 IoU를 구해 가장 높은 것과 짝짓는다.
  짝이 되려면 IoU ≥ 0.1 이거나 표시 상자 가운데가 정답 상자(+4px) 안에 있어야 한다.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

POS = {"FAIL", "SOURCE_CONFLICT"}
ANY = POS | {"REVIEW_REQUIRED"}


def run_case(case_dir: Path, out_root: Path, ocr) -> dict:
    from autouiqa.collect.image import ImageMeta
    from autouiqa.image_analysis import ImageJob, analyze_image
    from autouiqa.report.image_report import finalize_image_report
    t = json.loads((case_dir / "truth.json").read_text(encoding="utf-8"))
    inp = t["inputs"]  # ← 엔진에 넘기는 것은 여기뿐
    ds = inp.get("design_snapshot")
    design = (case_dir / ds) if ds and not Path(ds).is_absolute() else (Path(ds) if ds else None)
    job = ImageJob(image=case_dir / inp["image"], baseline=case_dir / inp["baseline"] if inp.get("baseline") else None,
                   spec_files=[Path(p) for p in inp.get("spec_files", [])], spec_refs=inp.get("spec_refs", []),
                   design_snapshot=design, figma_node=inp.get("figma_node"), css_width=inp.get("css_width"),
                   masks_px=[tuple(m) for m in inp.get("masks_px", [])], meta=ImageMeta(),
                   screen_id=(t.get("source") or {}).get("screen") or "image")
    t0 = time.perf_counter()
    run_dir, _ = analyze_image(job, out_root, ocr, run_id=t["id"])
    finalize_image_report(run_dir)
    return {"id": t["id"], "sec": round(time.perf_counter() - t0, 3), "run_dir": str(run_dir)}


def _iou(a, b):
    ix = max(0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]))
    iy = max(0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]))
    i = ix * iy
    u = a["width"] * a["height"] + b["width"] * b["height"] - i
    return i / u if u else 0.0


def _center_in(g, d, pad=4):
    cx, cy = d["x"] + d["width"] / 2, d["y"] + d["height"] / 2
    return g["x"] - pad <= cx <= g["x"] + g["width"] + pad and g["y"] - pad <= cy <= g["y"] + g["height"] + pad


def score(dataset: Path, runs: dict[str, dict]) -> dict:
    from autouiqa.models import CheckReport, Capture
    img = defaultdict(Counter)  # 그룹별 이미지 단위
    dft = defaultdict(Counter)  # 유형별 결함 단위
    ious, wrong_boxes, missed_loc = [], 0, 0
    verdict_ok = Counter()
    rq = Counter()  # 리포트 품질
    fails = []
    for cid, r in sorted(runs.items()):
        cd = dataset / "cases" / cid
        t = json.loads((cd / "truth.json").read_text(encoding="utf-8"))
        rd = Path(r["run_dir"])
        cap = Capture.model_validate_json((rd / "capture.json").read_text(encoding="utf-8"))
        rep = CheckReport.model_validate_json((rd / "checks.json").read_text(encoding="utf-8"))
        defects = json.loads((rd / "defects.json").read_text(encoding="utf-8"))["defects"]
        st = {d["status"] for d in defects}
        blocked = cap.status != "OK"
        conf, anyp = bool(st & POS), bool(st & ANY)
        gt = t.get("defect_present", False)
        ev = t["expected_verdict"]
        for g in ("all", t["category"], f"{t['category']}/{t['group']}"):
            c = img[g]
            c["n"] += 1
            c["blocked"] += blocked
            c["fail"] += conf
            c["review_only"] += (anyp and not conf)
            c["clean"] += (not anyp and not blocked)
            if gt:
                c["TP_conf"] += conf
                c["FN_conf"] += not conf
                c["TP_any"] += anyp
                c["FN_any"] += not anyp
            else:
                c["FP_conf"] += conf
                c["TN_conf"] += not conf
                c["FP_any"] += anyp
                c["TN_any"] += not anyp
        ok = {"NO_FAIL": not conf and not blocked, "BLOCKED": blocked, "NOT_FAIL_REVIEW_OK": not conf,
              "DEFECT": anyp}.get(ev, False)
        verdict_ok[(t["category"], ok)] += 1
        if not ok:
            fails.append({"id": cid, "expected": ev, "statuses": sorted(st), "blocked": blocked,
                          "titles": [d["title"][:110] for d in defects if d["status"] in POS][:3]})
        # 결함 단위
        places = [(d, p["bbox_css"]) for d in defects for p in (d.get("location") or {}).get("places", []) if p.get("bbox_css")]
        matched_places = set()
        for g_ in t.get("defects", []):
            gb = g_["bbox"]
            best = max(((_iou(gb, pb), i) for i, (_, pb) in enumerate(places)), default=(0.0, None))
            hit = [i for i, (_, pb) in enumerate(places) if _iou(gb, pb) >= 0.1 or _center_in(gb, pb)]
            c = dft[g_["type"]]
            c["n"] += 1
            if hit:
                i = best[1] if best[1] in hit else hit[0]
                d = places[i][0]
                matched_places.update(hit)
                c["found_any"] += 1
                c["found_fail"] += d["status"] in POS
                ious.append(_iou(gb, places[i][1]))
                # 리포트 품질: 실제·기대 결과가 정답과 맞는지(글자 유형만 비교 가능)
                if g_["type"] == "text_typo":
                    rq["typo_n"] += 1
                    acts = {o.get("actual") for o in d["occurrences"]}
                    rq["typo_actual_ok"] += g_["actual"] in acts
                    rq["typo_expected_ok"] += (d.get("expected") == g_["expected"])
                if len([h for h in hit if places[h][0]["defect_id"]]) and \
                        len({places[h][0]["defect_id"] for h in hit}) > 1:
                    rq["dup_defects_same_spot"] += 1
            else:
                c["missed"] += 1
                ious.append(0.0)
                missed_loc += 1
        if t.get("defects"):
            wrong_boxes += sum(1 for i in range(len(places)) if i not in matched_places)
        else:
            wrong_boxes += len(places) if not blocked else 0
            img["normal_marks"]["boxes"] += len(places) if t["category"] == "normal" else 0
        # 근거 없는 내용
        md = (rd / "report.md").read_text(encoding="utf-8") if (rd / "report.md").exists() else ""
        rq["reports"] += 1
        rq["repro_invented"] += sum(1 for d in defects if d.get("repro"))
        rq["bad_text"] += ("Playwright 에뮬레이션" in md or "image.invalid" in md)
        for d in defects:
            rq["defects"] += 1
            e = d.get("expected")
            if e and not any(ev_["type"] in ("SPECIFICATION", "DESIGN", "BASELINE") for ev_ in d.get("evidence", [])) \
                    and d["check_id"] not in ("DESIGN-TEXT", "DESIGN-COLOR", "DESIGN-POSITION", "SPEC-TEXT"):
                rq["expected_without_source"] += 1

    def prf(c, k):
        tp, fp, fn = c[f"TP_{k}"], c[f"FP_{k}"], c[f"FN_{k}"]
        p = tp / (tp + fp) if tp + fp else None
        r_ = tp / (tp + fn) if tp + fn else None
        f = 2 * p * r_ / (p + r_) if p and r_ else None
        return {"TP": tp, "FP": fp, "TN": c[f"TN_{k}"], "FN": fn, "precision": p, "recall": r_, "f1": f}

    secs = sorted(r["sec"] for r in runs.values())
    ok_n = len(secs)
    return {
        "image_level": {g: {"n": c["n"], "blocked": c["blocked"], "fail": c["fail"], "review_only": c["review_only"],
                            "clean": c["clean"], "confirmed": prf(c, "conf"), "with_review": prf(c, "any")}
                        for g, c in img.items() if g != "normal_marks"},
        "verdict_match": {f"{k[0]}/{'ok' if k[1] else 'ng'}": v for k, v in verdict_ok.items()},
        "defect_level": {k: dict(v) for k, v in dft.items()},
        "location": {"n": len(ious), "mean_iou": round(sum(ious) / len(ious), 3) if ious else None,
                     "iou_ge_0_5": sum(i >= 0.5 for i in ious), "iou_ge_0_75": sum(i >= 0.75 for i in ious),
                     "missed": missed_loc, "boxes_outside_truth": wrong_boxes,
                     "boxes_on_normal_images": img["normal_marks"]["boxes"]},
        "report_quality": dict(rq),
        "timing_sec": {"n": ok_n, "mean": round(statistics.mean(secs), 3), "median": round(statistics.median(secs), 3),
                       "p95": round(secs[min(ok_n - 1, int(ok_n * 0.95))], 3), "max": round(secs[-1], 3)} if secs else None,
        "verdict_failures": fails,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", help="케이스 id 접두어")
    args = ap.parse_args(argv)
    from autouiqa.ocr import windows_ocr
    cases = sorted(p for p in (args.dataset / "cases").iterdir() if p.is_dir() and (p / "truth.json").exists())
    if args.only:
        cases = [c for c in cases if c.name.startswith(args.only)]
    args.out.mkdir(parents=True, exist_ok=True)
    runs = {}
    for i, c in enumerate(cases, 1):
        if (args.out / c.name).exists():
            import shutil
            shutil.rmtree(args.out / c.name)
        runs[c.name] = run_case(c, args.out, windows_ocr)
        if i % 25 == 0:
            print(f"  {i}/{len(cases)}", flush=True)
    res = score(args.dataset, runs)
    (args.out / "score.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (args.out / "runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "verdict_failures"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

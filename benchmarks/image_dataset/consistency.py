"""같은 이미지 반복 분석 일관성 (Defect Image Analysis Phase 7, 2026-12-11).

한 케이스를 N번 분석해 판정 묶음(검사·상태·위치·메시지)이 매번 같은지 센다. OCR까지 매번 다시 돈다.
"""

import argparse
import json
import shutil
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def signature(run_dir: Path) -> str:
    from autouiqa.models import CheckReport
    rep = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    rows = sorted((r.check_id, r.status, r.message, None if r.bbox is None else
                   tuple(round(v, 1) for v in (r.bbox.x, r.bbox.y, r.bbox.width, r.bbox.height))) for r in rep.results)
    return json.dumps(rows, ensure_ascii=False)


def main(argv=None):
    from benchmarks.image_dataset.run_benchmark import run_case
    from autouiqa.ocr import windows_ocr
    ap = argparse.ArgumentParser()
    ap.add_argument("case", type=Path)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    sigs, secs = Counter(), []
    for i in range(args.n):
        out = args.out / f"rep{i:03d}"
        if out.exists():
            shutil.rmtree(out)
        r = run_case(args.case, out, windows_ocr)
        secs.append(r["sec"])
        sigs[signature(Path(r["run_dir"]))] += 1
        shutil.rmtree(out)
    res = {"case": args.case.name, "runs": args.n, "distinct_results": len(sigs), "most_common_share": max(sigs.values()) / args.n,
           "sec_mean": round(statistics.mean(secs), 3), "sec_max": round(max(secs), 3), "at": time.strftime("%Y-%m-%d %H:%M")}
    print(json.dumps(res, ensure_ascii=False))
    (args.out / f"consistency_{args.case.name}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()

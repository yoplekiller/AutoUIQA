"""AutoTC 결과 연동 (Phase 5, 2026-12-10): AutoTC가 만든 결과 JSON을 읽어 기획서 문구 검사에 요구사항·TC 번호를 붙인다.

- 파일로만 연동(AutoTC 레포는 읽지도 고치지도 않음 — 사용자가 결과 JSON 경로를 설정에 적음).
- 읽는 것: requirements[](requirement_id, source_id, original_text), test_cases[](tc_id, requirement_refs).
- 연결 규칙(규칙 기반, 추측 없음): 검사한 기획서 문구가 요구사항 원문에 **따옴표로 인용**돼 있으면 연결
  ("다음" 버튼 ↔ "다음 화면으로 이동"처럼 평범한 단어로 쓰인 건 연결 안 함). 호환 문자·공백은 같게 봄(NFKC).
  자리표시자 문구("찜 {n}")는 고정 글자 부분이 따옴표 안에 순서대로 있으면 연결.
- 연결 안 된 요구사항은 "화면 문구로 검증 안 함"일 뿐 — 통과·실패로 세지 않는다.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from autouiqa.checks.spec_text import _PLACEHOLDER, key


@dataclass
class Requirement:
    requirement_id: str
    source_id: str
    text: str
    tc_ids: list[str] = field(default_factory=list)
    file: str = ""


class AutoTCError(Exception):
    pass


def load_requirements(paths: list[Path]) -> list[Requirement]:
    reqs: dict[tuple[str, str], Requirement] = {}
    for p in paths:
        if not p.exists():
            raise AutoTCError(f"AutoTC 결과 파일 없음: {p.name}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise AutoTCError(f"AutoTC 결과 JSON 읽기 실패: {p.name}: {e}") from e
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict) or "requirements" not in item:
                raise AutoTCError(f"{p.name}: requirements[]가 없음 — AutoTC 기획서 TC 생성 결과인지 확인")
            for r in item["requirements"]:
                rq = Requirement(r["requirement_id"], r.get("source_id", ""), r.get("original_text", ""), file=p.name)
                reqs[(rq.source_id, rq.requirement_id)] = rq
            for tc in item.get("test_cases", []):
                for ref in tc.get("requirement_refs", []):
                    for (sid, rid), rq in reqs.items():
                        if rid == ref and rq.file == p.name and tc.get("tc_id") and tc["tc_id"] not in rq.tc_ids:
                            rq.tc_ids.append(tc["tc_id"])
    return list(reqs.values())


_OPEN, _CLOSE = "\"“'‘「『", "\"”'’」』"
_NOT_QUOTE = "[^\"“”'‘’「」『』]*?"


def _quoted_pattern(quote: str) -> re.Pattern | None:
    """원문에서 따옴표 안에 있는 그 문구만 찾는 정규식. 자리표시자는 따옴표가 아닌 아무 글자."""
    parts = [key(x) for x in _PLACEHOLDER.split(quote)]
    if not any(parts):
        return None
    body = _NOT_QUOTE.join(re.escape(x) for x in parts)
    return re.compile(rf"[{re.escape(_OPEN)}]\s*{body}\s*[{re.escape(_CLOSE)}]")


def link(quote: str, reqs: list[Requirement]) -> list[Requirement]:
    """문구를 따옴표 안에 담고 있는 요구사항들 — UI 문구로 인용한 경우만(평범한 단어로 쓰인 건 연결 안 함)."""
    pat = _quoted_pattern(quote)
    if pat is None:
        return []
    return [r for r in reqs if pat.search(key(r.text))]


def req_label(r: Requirement) -> str:
    return f"{r.source_id}/{r.requirement_id}" if r.source_id else r.requirement_id


SPEC_LINKED_CHECKS = {"SPEC-TEXT", "DESIGN-TEXT"}  # 기대값이 기획서 문구인 검사


def annotate(results, reqs: list[Requirement]):
    """검사 결과(기획서 문구 대조)에 요구사항·TC 번호를 붙인 새 목록과 추적표를 돌려준다."""
    out, table = [], {req_label(r): {"requirement": r, "quotes": {}} for r in reqs}
    for res in results:
        if res.check_id in SPEC_LINKED_CHECKS and res.expected and res.status != "NOT_APPLICABLE" \
                and (res.check_id == "SPEC-TEXT" or res.status == "SOURCE_CONFLICT"):
            hit = link(res.expected, reqs)
            if hit:
                res = res.model_copy(update={
                    "requirement_ids": sorted({req_label(r) for r in hit}),
                    "tc_ids": sorted({f"{r.source_id}/{t}" if r.source_id else t for r in hit for t in r.tc_ids})})
                for r in hit:
                    q = table[req_label(r)]["quotes"].setdefault(res.expected, {})
                    q[res.status] = q.get(res.status, 0) + 1
        out.append(res)
    trace = []
    for lab, v in table.items():
        r = v["requirement"]
        trace.append({"requirement_id": lab, "text": re.sub(r"\s+", " ", r.text)[:200], "tc_ids": r.tc_ids,
                      "quotes": [{"quote": q, "counts": c} for q, c in v["quotes"].items()]})
    return out, trace

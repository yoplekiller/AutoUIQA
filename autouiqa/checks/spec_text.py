"""기획서 문구 대조 (Phase 1-3, 2026-12-10).

화면 설정의 spec_refs가 가리키는 기획서 절에서 **따옴표로 감싼 문구만** 뽑아 화면 DOM 텍스트와 대조한다.
- 따옴표 없는 설명문은 대조하지 않는다(무엇이 화면 문구인지 추측하지 않음).
- 정확히 있음 → PASS / 거의 같은 문구만 있음 → FAIL(가장 가까운 실제 문구를 증빙) /
  없음 → REVIEW_REQUIRED(다른 상태 화면 문구일 수 있음) / 숨겨진 요소에만 있음 → REVIEW_REQUIRED.
- spec_refs나 기획서 파일이 없으면 NOT_APPLICABLE.
"""

import difflib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from autouiqa.checks.rules import make
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture, CheckResult, Evidence

RULE = "기획서 해당 절의 따옴표 문구를 공백·NFC 정규화 후 화면 텍스트와 대조"
NEAR_RATIO = 0.8
# 긴 문장(법적 고지 등)도 한 문구로 — 400자까지. 안쪽 “”·「」는 바깥 따옴표에 포함돼 따로 뽑히지 않음
_QUOTES = re.compile(r"“([^”\n]{1,400})”|\"([^\"\n]{1,400})\"|「([^」\n]{1,400})」|『([^』\n]{1,400})』|‘([^’\n]{1,400})’")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
# 기획서의 변수 자리 표시: {이름}, ○○, OO, [이름] → 아무 글자
_PLACEHOLDER = re.compile(r"\{[^}]+\}|○+|◯+|O{2,}|\[[^\]]+\]")


@dataclass
class SpecQuote:
    text: str
    file: str
    section: str
    line: int


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


def key(s: str) -> str:
    """대조용 키 — 보기엔 같은 호환 문자(㈜ = (주), 전각 ＡＢ = AB, ① = 1)를 같게 본다. 표시는 norm() 원문 그대로."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def _sections(md: str):
    """(heading, level, start_line, lines[]) — 절 본문은 같은 레벨 이하 다음 제목 전까지."""
    lines = md.splitlines()
    heads = [(i, len(m.group(1)), m.group(2)) for i, l in enumerate(lines) if (m := _HEADING.match(l))]
    for k, (i, lvl, title) in enumerate(heads):
        end = next((j for j, l2, _ in heads[k + 1:] if l2 <= lvl), len(lines))
        yield title, i, lines[i + 1:end]


def extract_quotes(spec_files: list[Path], refs: list[str]) -> tuple[list[SpecQuote], list[str]]:
    """refs마다 제목에 그 글자가 들어간 절을 찾아 따옴표 문구를 뽑는다. 못 찾은 ref 목록도 돌려준다."""
    quotes, missing = [], []
    for ref in refs:
        hit = False
        for f in spec_files:
            if not f.exists():
                continue
            for title, start, body in _sections(f.read_text(encoding="utf-8")):
                if norm(ref) not in norm(title):
                    continue
                hit = True
                for off, line in enumerate(body, start=start + 2):
                    for m in _QUOTES.finditer(line):
                        q = next(g for g in m.groups() if g)
                        if not re.search(r"\w", q):  # 글자·숫자 없는 것(쉼표 등)은 문구 아님
                            continue
                        # 변수 자리만 있는 따옴표("{이름}")는 무엇과도 일치해 버려 대조 불가 → 뺌
                        if not _PLACEHOLDER.sub("", q).strip():  # "찜 {n}"처럼 고정 글자가 한 글자라도 있으면 대조
                            continue
                        quotes.append(SpecQuote(norm(q), f.name, title, off))
        if not hit:
            missing.append(ref)
    seen, uniq = set(), []
    for q in quotes:
        if q.text not in seen:
            seen.add(q.text)
            uniq.append(q)
    return uniq, missing


def _pattern(q: str) -> re.Pattern | None:
    if not _PLACEHOLDER.search(q):
        return None
    parts = _PLACEHOLDER.split(q)
    return re.compile("^" + ".+?".join(re.escape(p) for p in parts) + "$")


def _candidates(cap: Capture):
    for el in cap.elements:
        for t in (el.text, el.full_text, el.name, el.form.placeholder if el.form else None):
            if t:
                yield el, norm(t)


def check_spec_text(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    screen = next((s for s in config.screens if s.id == cap.screen_id), None)
    if not screen or not screen.spec_refs or not config.sources.spec_files:
        return [make("SPEC-TEXT", RULE, cap, rel, "NOT_APPLICABLE", "이 화면에 연결된 기획서 절이 없음")]
    quotes, missing = extract_quotes(config.sources.spec_files, screen.spec_refs)
    out = []
    for ref in missing:
        out.append(make("SPEC-TEXT", RULE, cap, rel, "NOT_APPLICABLE",
                        f"기획서에서 절 '{ref}'를 못 찾음 — spec_refs 확인", target=f"ref:{ref}"))
    if not quotes:
        if not missing:
            out.append(make("SPEC-TEXT", RULE, cap, rel, "NOT_APPLICABLE", "연결된 절에 따옴표 문구가 없음"))
        return out

    if screen.spec_quotes:
        wanted = [norm(q) for q in screen.spec_quotes]
        have = {q.text for q in quotes}
        for w in wanted:
            if w not in have:
                out.append(make("SPEC-TEXT", RULE, cap, rel, "NOT_APPLICABLE",
                                f"spec_quotes의 '{w}'가 연결된 절에 따옴표 문구로 없음 — 설정 확인",
                                target=f"quote:{w}"))
        quotes = [q for q in quotes if q.text in wanted]
    cands = list(_candidates(cap))
    visible = [(el, t) for el, t in cands if el.visible]
    vkeys = [key(t) for _, t in visible]
    page_key = " ".join(vkeys)

    def split_match(qk: str) -> bool:
        """문구가 여러 요소에 걸치거나 긴 문장의 일부일 때.
        1) 연속한 요소 글자를 통째로 이어 붙인 것이 문구와 같으면 일치.
        2) 여러 단어 문구(띄어쓰기 포함)는 화면 글자 안에서 단어 경계에 맞으면 일치(컬리: 긴 문장 앞부분 인용).
        한 단어 문구가 더 긴 요소의 일부로만 있으면 불일치 — 2026-12-10 에뮬레이터에서 "Notification"이
        "Notifications"·"Notification history" 안에서 통과하던 것(예전엔 단순 부분 문자열)."""
        for a in range(len(vkeys)):
            joined = vkeys[a]
            for b in range(a + 1, min(a + 8, len(vkeys))):
                joined = joined + " " + vkeys[b]
                if joined == qk:
                    return True
                if len(joined) > len(qk):
                    break
        if " " not in qk:
            return False
        lb = r"(?<!\w)" if re.match(r"\w", qk[0]) else ""
        rb = r"(?!\w)" if re.match(r"\w", qk[-1]) else ""
        return re.search(lb + re.escape(qk) + rb, page_key) is not None

    for q in quotes:
        ev = [Evidence(type="SPECIFICATION", ref=f"{q.file}#{q.section} (줄 {q.line})", quote=q.text)]
        kw = dict(expected=q.text, evidence=ev, target=f"quote:{q.text}")
        qk = key(q.text)
        pat = _pattern(qk)

        def matches(t: str) -> bool:
            return bool(pat.match(key(t))) if pat else key(t) == qk

        exact = next(((el, t) for el, t in visible if matches(t)), None)
        if exact:
            out.append(make("SPEC-TEXT", RULE, cap, rel, "PASS", f"'{q.text}' 일치", el=exact[0], actual=exact[1], **kw))
            continue
        # 긴 문구(6자 이상)가 여러 요소에 걸치거나 긴 문장의 일부면 단어 경계에서 맞을 때만 일치(띄어쓰기 차이는 결함이라 무시하지 않음)
        if not pat and len(q.text) >= 6 and split_match(qk):
            out.append(make("SPEC-TEXT", RULE, cap, rel, "PASS", f"'{q.text}' 일치(여러 요소에 걸침)",
                            actual=q.text, confidence="medium", **kw))
            continue
        hidden = next(((el, t) for el, t in cands if not el.visible and matches(t)), None)
        if hidden:
            out.append(make("SPEC-TEXT", RULE, cap, rel, "REVIEW_REQUIRED",
                            f"'{q.text}'가 숨겨진 요소에만 있음 — 이 상태에서 보여야 하는지 확인",
                            el=hidden[0], actual=f"(숨김) {hidden[1]}", confidence="medium", **kw))
            continue
        best, best_ratio = None, 0.0
        if not pat:
            for el, t in visible:
                r = difflib.SequenceMatcher(None, qk, key(t)).ratio()
                if r > best_ratio:
                    best, best_ratio = (el, t), r
        if best and best_ratio >= NEAR_RATIO:
            out.append(make("SPEC-TEXT", RULE, cap, rel, "FAIL",
                            f"기획서 '{q.text}' ↔ 화면 '{best[1]}' (유사도 {best_ratio:.0%})",
                            el=best[0], actual=best[1], severity="high", **kw))
        else:
            out.append(make("SPEC-TEXT", RULE, cap, rel, "REVIEW_REQUIRED",
                            f"'{q.text}'가 이 화면에 없음 — 다른 상태(빈 화면·오류 등)의 문구인지 확인",
                            actual=best[1] if best else None, confidence="low", **kw))
    return out

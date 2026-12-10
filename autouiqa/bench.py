"""벤치마크 (Phase 1-6, 2026-12-10): 정상 화면에 결함을 런타임 주입해 검사별 검출(재현율)과 새로 생긴 오탐을 잰다.

방법
1) 정상 수집(clean) → 검사. clean에서 이미 나온 결과(fingerprint)는 "주입과 무관"으로 제외 기준.
2) 결함 종류마다 같은 화면을 다시 수집하되, 수집 직전에 주입 스크립트 실행(앱 레포·앱 파일은 안 건드림).
   주입 대상 요소에는 data-testid="bench-target"을 붙이고(id는 자손 CSS 경로를 바꿔 가짜 새 결과를 만듦),
   결과의 위치(bbox 중심)가 대상 요소 안이거나 선택자가 같으면 "대상을 가리킴".
3) 판정: 기대 검사가 주입 대상(페이지 단위 결함은 페이지)에서 FAIL/확인 필요를 냈으면 검출.
   clean에 없던 새 결과 중 대상이 아닌 것 = 주입이 만든 부수 결과(오탐 후보) — 따로 셈.
4) 주입이 적용 안 된 경우(대상 요소를 못 찾음 등)는 분모에서 빼고 "적용 안 됨"으로 따로 보고.

주의: 주입 결함은 실제 결함보다 단순하다 → 이 수치는 "주입 결함 기준"이라고 항상 함께 적는다.
"""

import json
from dataclasses import dataclass, field

TARGET = "bench-target"

# 주입 대상: 화면에서 보이는 첫 글자 요소(자기 글자가 있고, 버튼·입력 아님)
_PICK = """
const pick = () => {
  for (const el of document.body.querySelectorAll('h1,h2,h3,p,span,div,label,li')) {
    const own = Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim();
    const r = el.getBoundingClientRect();
    if (own.length >= 4 && r.width > 40 && r.height > 8 && r.top >= 0 && getComputedStyle(el).visibility !== 'hidden'
        && !el.closest('button,a,input,select,textarea,[role=button]')) return el;
  }
  return null;
};
"""
_PNG_2x1 = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAAD0lEQVR4nGOUqzjBwMAAAAY6AWAMrjEnAAAAAElFTkSuQmCC"  # 2×1 PNG(PIL로 생성)


def _wrap(body: str) -> str:
    return "() => {" + _PICK + body + "}"


@dataclass
class Injection:
    name: str
    description: str
    js: str  # page.evaluate에 넘길 함수 문자열
    expect: set[str]  # 검출로 인정할 check_id
    page_level: bool = False  # 요소가 아니라 페이지 단위(가로 스크롤·런타임 오류)
    needs_quote: bool = False  # 기획서 문구가 있는 화면만
    needs_baseline: bool = False


def _append(html: str) -> str:
    return _wrap(f"""const box = document.createElement('div'); box.innerHTML = {json.dumps(html)};
document.body.appendChild(box);""")


INJECTIONS = [
    Injection("truncation", "글자 요소 폭을 30px로 줄이고 넘침 숨김(말줄임 없음)", _wrap(f"""
const el = pick(); if (!el) return; el.dataset.testid = '{TARGET}';
Object.assign(el.style, {{width: '30px', maxWidth: '30px', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'clip', display: 'block'}});"""),
              {"TEXT-TRUNCATION"}),
    Injection("hscroll", "화면 폭보다 넓은 블록 추가(가로 스크롤)",
              _append(f'<div data-testid="{TARGET}" style="width:2400px;height:4px;background:#eee"></div>'),
              {"LAYOUT-HSCROLL", "LAYOUT-OFFSCREEN"}, page_level=True),
    Injection("broken-char", "글자 요소 끝에 깨진 문자(U+FFFD) 추가", _wrap(f"""
const el = pick(); if (!el) return; el.dataset.testid = '{TARGET}'; el.appendChild(document.createTextNode(' \\uFFFD\\uFFFD'));"""),
              {"TEXT-BROKEN-CHAR"}),
    Injection("image-load", "없는 주소의 이미지 추가",
              _append(f'<img data-testid="{TARGET}" src="/__bench_missing__.png" alt="상품 이미지" width="80" height="80">'),
              {"IMAGE-LOAD"}),
    Injection("image-alt", "alt 속성 없는 이미지 추가",
              _append(f'<img data-testid="{TARGET}" src="{_PNG_2x1}" width="80" height="40">'),
              {"IMAGE-ALT", "A11Y-AXE"}),
    Injection("image-ratio", "2:1 이미지를 정사각형으로 늘림(object-fit: fill)",
              _append(f'<img data-testid="{TARGET}" src="{_PNG_2x1}" alt="배너" style="width:80px;height:80px;object-fit:fill">'),
              {"IMAGE-RATIO"}),
    Injection("spec-text", "기획서 문구와 같은 글자의 한 글자를 바꿈", "",  # 화면별 문구로 만들어 씀(spec_text_js)
              {"SPEC-TEXT"}, needs_quote=True),
    Injection("text-overlap", "글자 요소 위에 다른 글자를 겹쳐 놓음", _wrap(f"""
const el = pick(); if (!el) return; const r = el.getBoundingClientRect();
const s = document.createElement('span'); s.dataset.testid = '{TARGET}'; s.textContent = '겹친 배지 글자';
Object.assign(s.style, {{position: 'absolute', left: (r.left + window.scrollX + 4) + 'px', top: (r.top + window.scrollY + 2) + 'px',
  font: getComputedStyle(el).font, color: '#d00', zIndex: 5}});
document.body.appendChild(s);"""), {"LAYOUT-TEXT-OVERLAP"}),
    Injection("touch-target", "16px 버튼 두 개를 붙여 추가",
              _append(f'<div data-testid="{TARGET}" style="display:inline-block;padding:0">'
                      '<button aria-label="빼기" style="width:16px;height:16px;padding:0">-</button>'
                      '<button aria-label="더하기" style="width:16px;height:16px;padding:0;margin-left:2px">+</button></div>'),
              {"A11Y-TOUCH-TARGET"}),
    Injection("a11y-button-name", "이름 없는 아이콘 버튼 추가",
              _append(f'<button data-testid="{TARGET}" style="width:44px;height:44px"><svg width="20" height="20" aria-hidden="true">'
                      '<circle cx="10" cy="10" r="8"/></svg></button>'),
              {"A11Y-AXE"}),
    Injection("runtime-error", "처리 안 된 JS 오류 발생", "() => { setTimeout(() => { throw new Error('bench injected error'); }, 0); }",
              {"RUNTIME-ERROR"}, page_level=True),
    Injection("visual-color", "글자 요소 색을 바꿈(기준 화면 대비)", _wrap(f"""
const el = pick(); if (!el) return; el.dataset.testid = '{TARGET}'; el.style.color = '#e11d48';"""),
              {"VISUAL-DIFF"}, needs_baseline=True),
]


def spec_text_js(quotes: list[str]) -> str:
    """화면에 있는 기획서 문구 중 하나를 골라 한 글자 바꾼다(마지막 글자 → 다른 글자)."""
    return "() => {" + f"""
const quotes = {json.dumps(quotes, ensure_ascii=False)};
for (const el of document.body.querySelectorAll('*')) {{
  const own = Array.from(el.childNodes).filter(n => n.nodeType === 3);
  const text = own.map(n => n.textContent).join('').trim();
  if (!text || !quotes.includes(text) || text.length < 3) continue;
  const r = el.getBoundingClientRect(); if (r.width === 0) continue;
  const node = own.find(n => n.textContent.trim()); const t = node.textContent;
  const i = t.trimEnd().length - 1; const c = t[i] === '다' ? '라' : '다';
  node.textContent = t.slice(0, i) + c + t.slice(i + 1); el.dataset.testid = '{TARGET}'; return;
}}
""" + "}"


@dataclass
class Score:
    applied: int = 0
    not_applied: int = 0
    detected: int = 0
    side_effects: int = 0  # 주입 뒤 새로 생긴 결과 중 대상이 아닌 것(오탐 후보)
    misses: list[str] = field(default_factory=list)
    side_examples: list[str] = field(default_factory=list)


def _target_box(cap):
    t = next((e for e in cap.elements if e.testid == TARGET), None)
    return t


def _hits_target(r, target) -> bool:
    if target is None:
        return False
    if r.selector and (r.selector == target.selector or target.selector in r.selector.split(" | ")):
        return True
    if r.bbox is None:
        return False
    b, t = r.bbox, target.bbox
    cx, cy = b.x + b.width / 2, b.y + b.height / 2
    return t.x - 2 <= cx <= t.x + t.width + 2 and t.y - 2 <= cy <= t.y + t.height + 2


FLAGGED = ("FAIL", "REVIEW_REQUIRED", "SOURCE_CONFLICT")


def result_key(r) -> tuple:
    """선택자가 바뀌어도 같은 결과인지 보는 키 — axe는 요소 하나가 늘면 다른 요소의 선택자를 바꿔 씀."""
    msg = r.message.rsplit(" · ", 1)[0] if r.check_id == "A11Y-AXE" else r.message
    return (r.screen_id, r.browser, r.viewport, r.check_id, r.status, msg)


def clean_index(results) -> tuple[set[str], set[tuple]]:
    """정상 수집에서 이미 표시된 것(통과는 제외 — 같은 대상의 통과→실패는 새 결과)."""
    flagged = [r for r in results if r.status in FLAGGED]
    return {r.fingerprint for r in flagged}, {result_key(r) for r in flagged}


def score_capture(inj: Injection, cap, results, clean: tuple[set[str], set[tuple]], sc: Score) -> None:
    """capture 하나의 결과로 점수 갱신. results = 그 capture의 CheckResult 목록, clean = clean_index()."""
    clean_fps, clean_keys = clean
    if cap.status != "OK":
        sc.not_applied += 1
        sc.misses.append(f"{cap.screen_id}/{cap.browser}/{cap.viewport.name}: 수집 {cap.status}")
        return
    target = _target_box(cap)
    applied = inj.page_level or target is not None
    if inj.name == "runtime-error":
        applied = True
    if not applied:
        sc.not_applied += 1
        return
    sc.applied += 1
    new = [r for r in results if r.status in FLAGGED and r.fingerprint not in clean_fps
           and result_key(r) not in clean_keys]
    hit = [r for r in new if r.check_id in inj.expect and (inj.page_level or _hits_target(r, target))]
    if hit:
        sc.detected += 1
    else:
        sc.misses.append(f"{cap.screen_id}/{cap.browser}/{cap.viewport.name}")
    for r in new:
        if r in hit or (r.check_id in inj.expect and inj.page_level):
            continue
        if _hits_target(r, target):
            continue  # 주입한 요소 자체에 대한 다른 검사 결과(예: 이미지에 axe) — 주입 결함의 일부
        sc.side_effects += 1
        if len(sc.side_examples) < 5:
            sc.side_examples.append(f"{r.check_id} {r.message[:80]}")

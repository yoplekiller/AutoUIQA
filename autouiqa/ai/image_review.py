"""오류 이미지 분석의 AI 보조 (Defect Image Analysis Phase 6, 2026-12-11).

기존 `ai/review.py`의 제공자(mock·Gemini)·프롬프트·응답 파싱을 그대로 쓰고, 이미지 분석에 필요한 것만 더한다.
- 기본 꺼짐. 외부 AI(gemini)는 `allow_external=True`(CLI `--ai-allow-external`)가 있어야만 보낸다.
- 대상: 규칙이 '확인 필요'로 남긴 위치 있는 결과만(같은 묶음은 1번). AI는 판정을 바꾸지 않는다 — 근거에 AI_SUGGESTED만 추가.
- 보내는 것: 결함 주변 잘라낸 조각(처리용 사본이라 마스크 영역은 이미 검게 가려짐) + 정상 이미지가 있으면 같은 자리 조각,
  규칙·판정 메시지(마스킹). 전체 이미지·기획서 원문은 보내지 않는다.
- 비용: 분석 1회당 최대 호출 수, 일일 추정 비용 상한(장부 파일), 같은 조각·같은 질문은 캐시(이미지·기준 자료가 바뀌면
  조각·메시지가 달라져 키가 바뀜 = 해시 기반 무효화). 요청마다 토큰과 '토큰 기준 추정 금액'을 기록(실제 청구 금액 아님).
- 호출 실패: 그 항목은 AI 의견 없이 규칙 결과 그대로.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw

from autouiqa.ai.review import PROMPT, VERDICT_KO, AIAnswer, AIError, gemini_provider, mock_provider
from autouiqa.collect.safety import mask_sensitive
from autouiqa.models import Capture, CheckReport, Evidence

PAD = 40
IMAGE_NOTE = ("이미지는 사람이 캡처한 화면에서 후보 주변을 잘라낸 것입니다(검은 칸 = 개인정보 가림). "
              "왼쪽이 정상 이미지, 오른쪽이 오류 이미지면 둘을 비교하세요. 글자는 OCR로 읽은 값이라 오독일 수 있습니다.\n")


@dataclass
class ImageAIOptions:
    provider: str = "mock"  # mock | gemini
    model: str | None = None
    allow_external: bool = False  # 외부 전송 명시 허용(gemini 필수)
    api_key_env: str = "GEMINI_API_KEY"
    max_calls: int = 5  # 분석 1회당
    daily_cap_krw: float = 100.0  # 하루 추정 비용 상한(장부 기준)
    est_cost_per_call_krw: float = 3.0  # 호출 전 상한 검사용(2026-12-10 실측 평균 1.7원, 여유)
    price_input_usd_per_mtok: float | None = None
    price_output_usd_per_mtok: float | None = None
    krw_per_usd: float = 1400.0
    cache_dir: Path = field(default_factory=lambda: Path.home() / ".autouiqa" / "ai_cache")


def _crop(img: Image.Image, box: tuple[float, float, float, float], scale: float) -> Image.Image:
    x, y, w, h = (v * scale for v in box)
    pad = PAD * scale
    x0, y0 = max(0, int(x - pad)), max(0, int(y - pad))
    x1, y1 = min(img.width, int(x + w + pad)), min(img.height, int(y + h + pad))
    c = img.crop((x0, y0, x1, y1)).copy()
    ImageDraw.Draw(c).rectangle((x - x0, y - y0, x - x0 + w, y - y0 + h), outline=(230, 0, 0), width=max(2, int(scale)))
    return c


def make_crop(run_dir: Path, cap: Capture, r) -> bytes | None:
    """처리용 사본(original.png, 마스크 칠해짐)에서 잘라냄. 정상 이미지(baseline.png)가 있으면 [정상 | 오류]."""
    b = r.bbox
    if b is None or not cap.screenshot:
        return None
    with Image.open(run_dir / cap.screenshot) as im:
        cur = im.convert("RGB")
    dpr = cap.viewport.device_scale_factor
    crops = [_crop(cur, (b.x, b.y, b.width, b.height), dpr)]
    base_p = run_dir / "baseline.png"
    if base_p.exists():
        with Image.open(base_p) as im:
            base = im.convert("RGB")
        k = dpr * base.width / cur.width
        crops.insert(0, _crop(base, (b.x, b.y, b.width, b.height), k))
    w = sum(c.width for c in crops) + 16 * (len(crops) - 1)
    out = Image.new("RGB", (w, max(c.height for c in crops)), "white")
    x = 0
    for c in crops:
        out.paste(c, (x, 0))
        x += c.width + 16
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def _ledger(opts: ImageAIOptions) -> Path:
    return opts.cache_dir.parent / f"ai_ledger_{date.today().isoformat()}.json"


def spent_today(opts: ImageAIOptions) -> float:
    p = _ledger(opts)
    return json.loads(p.read_text(encoding="utf-8")).get("est_krw", 0.0) if p.exists() else 0.0


def _add_spend(opts: ImageAIOptions, krw: float) -> None:
    p = _ledger(opts)
    p.parent.mkdir(parents=True, exist_ok=True)
    cur = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"est_krw": 0.0, "calls": 0}
    cur["est_krw"] = round(cur["est_krw"] + krw, 2)
    cur["calls"] += 1
    p.write_text(json.dumps(cur), encoding="utf-8")


def _cost(opts: ImageAIOptions, a: AIAnswer) -> float:
    """토큰 기준 추정 금액(원). 가격 미설정이면 사전 추정값."""
    if opts.price_input_usd_per_mtok is None or opts.price_output_usd_per_mtok is None:
        return opts.est_cost_per_call_krw
    usd = a.input_tokens / 1e6 * opts.price_input_usd_per_mtok + a.output_tokens / 1e6 * opts.price_output_usd_per_mtok
    return round(usd * opts.krw_per_usd, 2)


def _targets(report: CheckReport) -> list:
    seen, out = set(), []
    for r in report.results:
        if r.status == "REVIEW_REQUIRED" and r.bbox is not None and r.fingerprint not in seen:
            seen.add(r.fingerprint)
            out.append(r)
    return out


def plan_image_ai(run_dir: Path, opts: ImageAIOptions) -> dict:
    report = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    t = _targets(report)
    n = min(len(t), opts.max_calls)
    return {"targets": len(t), "calls_max": n, "skipped_by_limit": len(t) - n,
            "est_cost_krw_max": round(n * opts.est_cost_per_call_krw, 1), "spent_today_krw": spent_today(opts),
            "daily_cap_krw": opts.daily_cap_krw, "provider": opts.provider, "model": opts.model,
            "sends": "후보 주변 잘라낸 조각(마스크 영역 검게 가림, 정상 이미지 같은 자리 포함) + 규칙·판정 메시지(마스킹)"}


def _provider(opts: ImageAIOptions, provider=None):
    if provider:
        return provider
    if opts.provider == "mock":
        return mock_provider
    if opts.provider == "gemini":
        if not opts.allow_external:
            raise AIError("외부 AI 전송이 허용되지 않았습니다(--ai-allow-external 없음) — 이미지를 보내지 않음")
        if not opts.model:
            raise AIError("gemini는 모델을 지정해야 합니다(--ai-model)")
        key = os.environ.get(opts.api_key_env)
        if not key:
            raise AIError(f"환경변수 {opts.api_key_env}가 없습니다")
        return gemini_provider(opts.model, key)
    raise AIError(f"알 수 없는 AI 제공자: {opts.provider}")


def run_image_ai(run_dir: Path, opts: ImageAIOptions, provider=None) -> dict:
    call = _provider(opts, provider)  # 허용·키 확인을 먼저 — 실패하면 아무것도 보내지 않음
    free = provider is None and opts.provider == "mock"  # 내장 시험용 mock은 비용 0 — 일일 장부에 안 남김
    checks_path = run_dir / "checks.json"
    report = CheckReport.model_validate_json(checks_path.read_text(encoding="utf-8"))
    cap = Capture.model_validate_json((run_dir / "capture.json").read_text(encoding="utf-8"))
    label = f"{opts.provider}/{opts.model or '-'}"
    usage = {"provider": label, "calls": 0, "cache_hits": 0, "errors": 0, "skipped_by_limit": 0, "skipped_by_daily_cap": 0,
             "input_tokens": 0, "output_tokens": 0, "est_cost_krw": 0.0, "requests": [],
             "cost_note": "토큰 기준 추정 금액(실제 청구 금액 아님 — 청구는 제공자 콘솔에서 확인)"
             if opts.price_input_usd_per_mtok is not None else "가격 미설정 — 호출당 사전 추정값으로 계산(실제 청구 금액 아님)"}
    answers: dict[str, AIAnswer] = {}
    opts.cache_dir.mkdir(parents=True, exist_ok=True)
    for r in _targets(report):
        png = make_crop(run_dir, cap, r)
        if png is None:
            continue
        prompt = PROMPT.format(design_note=IMAGE_NOTE, rule=r.rule, check_id=r.check_id, message=mask_sensitive(r.message),
                               expected=mask_sensitive(r.expected) or "-", actual=mask_sensitive(r.actual) or "-")
        key = hashlib.sha256(label.encode() + b"\0" + prompt.encode("utf-8") + b"\0" + png).hexdigest()
        cpath = opts.cache_dir / f"{key}.json"
        if cpath.exists():
            a = AIAnswer(**json.loads(cpath.read_text(encoding="utf-8")))
            answers[r.fingerprint] = a
            usage["cache_hits"] += 1
            usage["requests"].append({"fingerprint": r.fingerprint, "cached": True, "est_cost_krw": 0.0})
            continue
        if usage["calls"] >= opts.max_calls:
            usage["skipped_by_limit"] += 1
            continue
        if not free and spent_today(opts) + opts.est_cost_per_call_krw > opts.daily_cap_krw:
            usage["skipped_by_daily_cap"] += 1
            continue
        usage["calls"] += 1
        try:
            a = call(prompt, png)
        except AIError as e:
            usage["errors"] += 1
            usage["requests"].append({"fingerprint": r.fingerprint, "cached": False, "error": str(e)[:200]})
            if not free:
                _add_spend(opts, opts.est_cost_per_call_krw)  # 실패해도 청구됐을 수 있어 추정치로 보수적으로 기록
            continue  # 규칙 결과 그대로
        krw = 0.0 if free else _cost(opts, a)
        if not free:
            _add_spend(opts, krw)
        usage["input_tokens"] += a.input_tokens
        usage["output_tokens"] += a.output_tokens
        usage["est_cost_krw"] = round(usage["est_cost_krw"] + krw, 2)
        usage["requests"].append({"fingerprint": r.fingerprint, "cached": False, "input_tokens": a.input_tokens,
                                  "output_tokens": a.output_tokens, "est_cost_krw": krw})
        if a.verdict in VERDICT_KO and not a.reason.startswith("응답 형식"):
            cpath.write_text(json.dumps(a.__dict__, ensure_ascii=False), encoding="utf-8")
        answers[r.fingerprint] = a
    new = []
    for r in report.results:
        a = answers.get(r.fingerprint)
        if a and r.status == "REVIEW_REQUIRED":  # 상태는 그대로
            ev = Evidence(type="AI_SUGGESTED", ref=label, quote=f"AI 참고 의견: {VERDICT_KO[a.verdict]} — {a.reason}")
            r = r.model_copy(update={"evidence": [x for x in r.evidence if x.type != "AI_SUGGESTED"] + [ev]})
        new.append(r)
    usage["verdicts"] = {k: sum(1 for a in answers.values() if a.verdict == k) for k in VERDICT_KO}
    usage["cost_krw"] = usage["est_cost_krw"]  # 기존 리포트 표시와 호환
    checks_path.write_text(report.model_copy(update={"results": new, "ai_usage": usage}).model_dump_json(indent=1),
                           encoding="utf-8")
    return usage

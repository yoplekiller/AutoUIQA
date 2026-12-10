"""AI 보조 판단 (Phase 4, 2026-12-10): "확인 필요" 결과에 AI 의견을 참고 근거로 붙인다.

원칙(AGENTS 규칙 2·6)
1) 기본 꺼짐. 켜려면 설정 ai.enabled + (외부 AI면) send_external + 키 환경변수.
2) AI는 판정을 바꾸지 않는다 — 상태는 그대로 REVIEW_REQUIRED, 근거에 AI_SUGGESTED로만 추가.
3) 보내는 것: 결함 주변을 잘라낸 증빙 이미지(가린 영역은 이미 가려짐) + 규칙·판정 메시지(민감정보 마스킹).
   기획서 원문·전체 스크린샷은 보내지 않는다.
4) 비용: 실행 전 --dry-run으로 호출 수·추정 비용 확인. max_calls 상한. 실제 사용량(토큰)을 기록.
5) 같은 결함 묶음(fingerprint)은 한 번만 묻는다.
"""

import base64
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from autouiqa.collect.safety import mask_sensitive
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture, CheckReport, Evidence

VERDICT_KO = {"likely_defect": "결함 가능성 높음", "likely_intended": "의도된 것으로 보임", "unsure": "판단 어려움"}
PROMPT = """당신은 모바일 웹 UI QA 보조자입니다. 자동 규칙 검사가 '확인 필요'로 남긴 항목을 이미지와 함께 봅니다.
이미지는 결함 후보 주변을 잘라낸 것이고, 색 박스가 후보 위치입니다.
규칙: {rule}
검사: {check_id}
판정 메시지: {message}
기대값: {expected}
실제값: {actual}

이 항목이 사용자에게 문제가 되는 결함인지, 디자인 의도로 보이는지 판단하세요.
확실하지 않으면 unsure. 이미지에 보이지 않는 사실을 지어내지 마세요.
JSON 하나로만 답하세요: {{"verdict": "likely_defect" | "likely_intended" | "unsure", "reason": "한국어 120자 이내 이유"}}"""


@dataclass
class AIAnswer:
    verdict: str
    reason: str
    input_tokens: int = 0
    output_tokens: int = 0


class AIError(Exception):
    pass


# ── 제공자 ──
def mock_provider(prompt: str, image_png: bytes) -> AIAnswer:
    """네트워크 없는 시험용 — 메시지 길이로 결정적으로 답함(판단 품질과 무관)."""
    return AIAnswer("unsure", f"[mock] 시험용 응답(이미지 {len(image_png)}바이트)", len(prompt) // 4, 20)


def gemini_provider(model: str, api_key: str, post: Callable[[str, dict, dict], dict] | None = None):
    def _post(url: str, headers: dict, body: dict) -> dict:
        import urllib.request
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={**headers, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.loads(res.read().decode("utf-8"))

    send = post or _post

    def call(prompt: str, image_png: bytes) -> AIAnswer:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        body = {"contents": [{"parts": [{"text": prompt},
                                        {"inline_data": {"mime_type": "image/png",
                                                         "data": base64.b64encode(image_png).decode()}}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
        try:
            data = send(url, {"x-goog-api-key": api_key}, body)  # 키는 헤더로만(주소·로그에 안 남김)
        except Exception as e:  # 키가 메시지에 섞여 나오지 않게 종류만
            raise AIError(f"Gemini 호출 실패: {type(e).__name__}") from None
        usage = data.get("usageMetadata", {})
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError):
            return AIAnswer("unsure", "응답에 내용 없음", usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))
        ans = parse_answer(text)
        ans.input_tokens, ans.output_tokens = usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)
        return ans

    return call


def parse_answer(text: str) -> AIAnswer:
    m = re.search(r"\{.*\}", text, re.S)
    try:
        obj = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        obj = {}
    verdict = obj.get("verdict")
    if verdict not in VERDICT_KO:
        return AIAnswer("unsure", "응답 형식이 약속과 다름 — 사용 안 함")
    return AIAnswer(verdict, str(obj.get("reason", ""))[:200])


# ── 대상 고르기 ──
def pick_targets(report: CheckReport) -> list:
    """확인 필요 결과 중 위치가 있는 것, 묶음(fingerprint)마다 하나."""
    seen, out = set(), []
    for r in report.results:
        if r.status == "REVIEW_REQUIRED" and r.bbox is not None and r.fingerprint not in seen:
            seen.add(r.fingerprint)
            out.append(r)
    return out


def plan(config: ProjectConfig, report: CheckReport) -> dict:
    targets = pick_targets(report)
    n = min(len(targets), config.ai.max_calls)
    return {"targets": len(targets), "calls": n, "skipped_by_limit": len(targets) - n,
            "est_cost_krw": round(n * config.ai.est_cost_per_call_krw), "provider": config.ai.provider,
            "model": config.ai.model, "sends": "결함 주변 잘라낸 이미지 + 규칙·판정 메시지(마스킹). 기획서 원문·전체 화면 아님"}


def _provider(config: ProjectConfig, provider=None):
    if provider:
        return provider
    if config.ai.provider == "mock":
        return mock_provider
    if config.ai.provider == "gemini":
        key = os.environ.get(config.ai.api_key_env)
        if not key:
            raise AIError(f"환경변수 {config.ai.api_key_env}가 없습니다")
        return gemini_provider(config.ai.model, key)
    raise AIError("ai.provider가 none입니다")


def run_ai_review(config: ProjectConfig, run_dir: Path, provider=None) -> dict:
    from autouiqa.report.evidence import make_evidence
    if not config.ai.enabled:
        raise AIError("설정에서 ai.enabled가 꺼져 있습니다(기본값). 켜기 전에 --dry-run으로 비용 확인")
    call = _provider(config, provider)
    checks_path = run_dir / "checks.json"
    report = CheckReport.model_validate_json(checks_path.read_text(encoding="utf-8"))
    targets = pick_targets(report)[: config.ai.max_calls]
    tmp_dir = run_dir / "ai_crops"
    answers: dict[str, AIAnswer] = {}
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "errors": 0}
    for r in targets:
        cap = Capture.model_validate_json((run_dir / r.capture).read_text(encoding="utf-8"))
        img = make_evidence(run_dir, cap, r, f"ai_crops/{r.fingerprint}.png")
        if not img.path:
            continue
        png = (run_dir / img.path).read_bytes()
        prompt = PROMPT.format(rule=r.rule, check_id=r.check_id, message=mask_sensitive(r.message),
                               expected=mask_sensitive(r.expected) or "-", actual=mask_sensitive(r.actual) or "-")
        try:
            ans = call(prompt, png)
        except AIError as e:
            usage["errors"] += 1
            ans = AIAnswer("unsure", str(e))
        usage["calls"] += 1
        usage["input_tokens"] += ans.input_tokens
        usage["output_tokens"] += ans.output_tokens
        answers[r.fingerprint] = ans
    if tmp_dir.exists():
        for p in tmp_dir.glob("*.png"):
            p.unlink()
        tmp_dir.rmdir()

    label = f"{config.ai.provider}/{config.ai.model or '-'}"
    new_results = []
    for r in report.results:
        a = answers.get(r.fingerprint)
        if a and r.status == "REVIEW_REQUIRED":  # 상태는 그대로 — 근거만 추가
            ev = Evidence(type="AI_SUGGESTED", ref=label, quote=f"AI 참고 의견: {VERDICT_KO[a.verdict]} — {a.reason}")
            r = r.model_copy(update={"evidence": [x for x in r.evidence if x.type != "AI_SUGGESTED"] + [ev]})
        new_results.append(r)
    ai = config.ai
    cost = None
    if ai.price_input_usd_per_mtok is not None and ai.price_output_usd_per_mtok is not None:
        usd = usage["input_tokens"] / 1e6 * ai.price_input_usd_per_mtok + usage["output_tokens"] / 1e6 * ai.price_output_usd_per_mtok
        cost = round(usd * ai.krw_per_usd, 1)
    usage.update({"provider": label, "cost_krw": cost,
                  "cost_note": None if cost is not None else "가격 미설정 — 토큰 수만 기록(ai.price_*_usd_per_mtok)",
                  "verdicts": {k: sum(1 for a in answers.values() if a.verdict == k) for k in VERDICT_KO}})
    report = report.model_copy(update={"results": new_results, "ai_usage": usage})
    checks_path.write_text(report.model_dump_json(indent=1), encoding="utf-8")
    return usage

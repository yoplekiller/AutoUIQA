"""Figma REST로 디자인 스냅샷 만들기 (Phase 2, 2026-12-10).

토큰은 환경변수 FIGMA_TOKEN에서만 읽는다(설정 파일·로그에 남기지 않음). 읽기 전용 GET만 쓴다.
실행 전 사용자 승인 필요(외부 서비스 호출, AGENTS 6). 검사 단계는 저장된 스냅샷만 읽는다.
"""

import json
import os
import urllib.parse
import urllib.request
from collections import defaultdict

from autouiqa.config import ProjectConfig
from autouiqa.sources.design_snapshot import DesignSnapshot, snapshot_from_rest

API = "https://api.figma.com/v1"


class FigmaError(Exception):
    pass


def nodes_url(file_key: str, node_ids: list[str], version: str | None = None) -> str:
    q = {"ids": ",".join(n.replace("-", ":") for n in node_ids)}
    if version:
        q["version"] = version  # 특정 버전 고정(재현성)
    return f"{API}/files/{urllib.parse.quote(file_key)}/nodes?{urllib.parse.urlencode(q)}"


def _get(url: str, token: str, opener=urllib.request.urlopen) -> dict:
    req = urllib.request.Request(url, headers={"X-Figma-Token": token})
    try:
        with opener(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise FigmaError(f"Figma API HTTP {e.code} — 토큰 권한·파일 접근·요청 한도 확인") from None


def fetch_snapshot(config: ProjectConfig, opener=urllib.request.urlopen) -> DesignSnapshot:
    token = os.environ.get("FIGMA_TOKEN")
    if not token:
        raise FigmaError("환경변수 FIGMA_TOKEN이 없습니다")
    groups: dict[tuple[str, str | None], list[str]] = defaultdict(list)
    for s in config.screens:
        if s.figma:
            groups[(s.figma.file_key, s.figma.version)].append(s.figma.node_id)
    if not groups:
        raise FigmaError("figma가 지정된 화면이 없습니다")
    responses = [(key, _get(nodes_url(key, ids, ver), token, opener)) for (key, ver), ids in groups.items()]
    return snapshot_from_rest(responses)

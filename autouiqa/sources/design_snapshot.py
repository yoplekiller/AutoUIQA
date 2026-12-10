"""디자인 스냅샷 (Phase 2, 2026-12-10).

검사기는 Figma를 직접 부르지 않고 이 JSON만 읽는다(실행마다 API 호출 없음, 같은 입력 → 같은 결과).
스냅샷은 Figma REST `GET /v1/files/:key/nodes?ids=` 응답(또는 같은 모양의 JSON)을 변환해 만든다.

좌표는 프레임 왼쪽 위 기준(px). 색은 #RRGGBB(+알파). 숨김 레이어는 뺀다.
"""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class DesignNode(BaseModel):
    id: str
    name: str
    type: str  # TEXT, FRAME, RECTANGLE, INSTANCE, ...
    path: str  # 부모 레이어 이름들(증빙용)
    x: float
    y: float
    width: float
    height: float
    text: str | None = None
    font_family: str | None = None
    font_size: float | None = None
    font_weight: float | None = None
    line_height_px: float | None = None
    letter_spacing: float | None = None
    text_align: str | None = None
    color: str | None = None  # TEXT: 글자색, 그 외: 첫 번째 단색 채우기
    opacity: float = 1.0
    has_image_fill: bool = False
    corner_radius: float | None = None


class DesignFrame(BaseModel):
    file_key: str
    node_id: str
    version: str | None = None
    name: str
    width: float
    height: float
    nodes: list[DesignNode]
    image: str | None = None  # 프레임을 1배율로 그린 PNG(스냅샷 파일 기준 상대 경로) — AI 보조에 시안·실제를 나란히 보낼 때만 씀


class DesignSnapshot(BaseModel):
    source: Literal["figma-rest", "figma-mcp", "manual"]
    created_at: str
    frames: list[DesignFrame] = Field(default_factory=list)

    def frame(self, node_id: str) -> DesignFrame | None:
        nid = node_id.replace("-", ":")
        return next((f for f in self.frames if f.node_id.replace("-", ":") == nid), None)


def _hex(color: dict, opacity: float = 1.0) -> str:
    r, g, b = (round(color.get(k, 0) * 255) for k in ("r", "g", "b"))
    a = color.get("a", 1.0) * opacity
    return f"#{r:02X}{g:02X}{b:02X}" + ("" if a >= 0.999 else f"{round(a * 255):02X}")


def _first_solid(fills) -> str | None:
    for f in fills or []:
        if f.get("visible", True) and f.get("type") == "SOLID":
            return _hex(f.get("color", {}), f.get("opacity", 1.0))
    return None


def frame_from_figma(doc: dict, file_key: str, version: str | None = None) -> DesignFrame:
    """Figma REST 노드 JSON(document) 하나 → DesignFrame."""
    fb = doc.get("absoluteBoundingBox") or {}
    ox, oy = fb.get("x", 0), fb.get("y", 0)
    nodes: list[DesignNode] = []

    def walk(n: dict, path: list[str]):
        if n.get("visible", True) is False:
            return  # 숨김 레이어와 그 자식은 화면에 없음
        bb = n.get("absoluteBoundingBox")
        if bb and n is not doc:
            style = n.get("style") or {}
            is_text = n.get("type") == "TEXT"
            nodes.append(DesignNode(
                id=n["id"], name=n.get("name", ""), type=n.get("type", ""), path=" / ".join(path),
                x=bb["x"] - ox, y=bb["y"] - oy, width=bb["width"], height=bb["height"],
                text=n.get("characters") if is_text else None,
                font_family=style.get("fontFamily") if is_text else None,
                font_size=style.get("fontSize") if is_text else None,
                font_weight=style.get("fontWeight") if is_text else None,
                line_height_px=style.get("lineHeightPx") if is_text else None,
                letter_spacing=style.get("letterSpacing") if is_text else None,
                text_align=style.get("textAlignHorizontal") if is_text else None,
                color=_first_solid(n.get("fills")),
                opacity=n.get("opacity", 1.0),
                has_image_fill=any(f.get("type") == "IMAGE" for f in n.get("fills") or []),
                corner_radius=n.get("cornerRadius"),
            ))
        for c in n.get("children") or []:
            walk(c, path + [n.get("name", "")])

    walk(doc, [])
    return DesignFrame(file_key=file_key, node_id=doc["id"], version=version, name=doc.get("name", ""),
                       width=fb.get("width", 0), height=fb.get("height", 0), nodes=nodes)


def snapshot_from_rest(responses: list[tuple[str, dict]], source: str = "figma-rest") -> DesignSnapshot:
    """[(file_key, GET /v1/files/:key/nodes 응답)] → 스냅샷."""
    frames = []
    for file_key, resp in responses:
        version = resp.get("version")
        for _nid, entry in (resp.get("nodes") or {}).items():
            if entry and entry.get("document"):
                frames.append(frame_from_figma(entry["document"], file_key, version))
    return DesignSnapshot(source=source, created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                          frames=frames)


def load_snapshot(path: str | Path) -> DesignSnapshot:
    return DesignSnapshot.model_validate_json(Path(path).read_text(encoding="utf-8"))

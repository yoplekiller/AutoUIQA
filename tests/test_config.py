"""설정 모델·CLI (Phase 1-1). 브라우저·네트워크 없음."""

import copy

import pytest
import yaml
from pydantic import ValidationError

from autouiqa.cli import SAMPLE_CONFIG, main
from autouiqa.config import DEFAULT_VIEWPORTS, ProjectConfig, load_config

BASE = {
    "name": "t",
    "base_url": "https://qa.example.com/",
    "screens": [{"id": "home", "name": "홈", "url": "/"}],
}


def _cfg(**over):
    data = copy.deepcopy(BASE)
    data.update(over)
    return ProjectConfig.model_validate(data)


def test_minimal_config_gets_safe_defaults():
    c = _cfg()
    assert c.base_url == "https://qa.example.com"
    assert c.browsers == ["chromium"]
    assert [v.name for v in c.viewports] == [v.name for v in DEFAULT_VIEWPORTS]
    assert c.safety.allowed_domains == ["qa.example.com"] and c.safety.read_only
    assert "결제" in c.safety.blocked_action_words
    assert c.ai.enabled is False


def test_unknown_key_is_rejected():
    with pytest.raises(ValidationError, match="viewprots"):
        _cfg(viewprots=[])


def test_duplicate_screen_ids():
    with pytest.raises(ValidationError, match="중복"):
        _cfg(screens=[{"id": "a", "name": "1", "url": "/"}, {"id": "a", "name": "2", "url": "/x"}])


def test_screen_url_outside_allowed_domain():
    with pytest.raises(ValidationError, match="허용 도메인 밖"):
        _cfg(screens=[{"id": "a", "name": "1", "url": "https://www.real-shop.com/cart"}])


def test_subdomain_and_wildcard_allowed():
    c = _cfg(safety={"allowed_domains": ["*.example.com"]},
             screens=[{"id": "a", "name": "1", "url": "https://img.example.com/x"}])
    assert c.screen_url(c.screens[0]) == "https://img.example.com/x"
    assert _cfg().screen_url(_cfg().screens[0]) == "https://qa.example.com/"


def test_base_url_must_be_in_allowed_domains():
    with pytest.raises(ValidationError, match="allowed_domains"):
        _cfg(safety={"allowed_domains": ["other.com"]})


def test_base_url_must_be_absolute_http():
    with pytest.raises(ValidationError, match="http"):
        _cfg(base_url="localhost:5173")


def test_screen_viewport_reference_must_exist():
    with pytest.raises(ValidationError, match="viewport"):
        _cfg(screens=[{"id": "a", "name": "1", "url": "/", "viewports": ["999"]}])


def test_mask_screen_reference_must_exist():
    with pytest.raises(ValidationError, match="없는 화면"):
        _cfg(masks=[{"selector": ".ad", "reason": "광고", "screens": ["nope"]}])


def test_ai_requires_provider_and_explicit_external_consent():
    with pytest.raises(ValidationError, match="provider"):
        _cfg(ai={"enabled": True})
    with pytest.raises(ValidationError, match="send_external"):
        _cfg(ai={"enabled": True, "provider": "gemini"})
    with pytest.raises(ValidationError, match="model"):
        _cfg(ai={"enabled": True, "provider": "gemini", "send_external": True})
    assert _cfg(ai={"enabled": True, "provider": "gemini", "send_external": True, "model": "gemini-x"}).ai.enabled
    assert _cfg(ai={"enabled": True, "provider": "mock"}).ai.enabled  # 시험용은 외부 전송 없음


def test_auth_accepts_env_var_names_not_secrets():
    assert _cfg(auth={"username_env": "QA_USER", "password_env": "QA_PASS"}).auth.password_env == "QA_PASS"
    with pytest.raises(ValidationError):
        _cfg(auth={"password_env": "my secret pw!"})


def test_browsers_limited_to_playwright_engines():
    with pytest.raises(ValidationError):
        _cfg(browsers=["safari"])
    with pytest.raises(ValidationError):
        _cfg(browsers=[])


def test_load_config_resolves_relative_paths(tmp_path):
    data = copy.deepcopy(BASE)
    data["sources"] = {"spec_files": ["spec.md"], "design_snapshot": "design.json"}
    data["auth"] = {"storage_state": "auth.json"}
    p = tmp_path / "proj" / "config.yaml"
    p.parent.mkdir()
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    c = load_config(p)
    assert c.sources.spec_files == [p.parent / "spec.md"]
    assert c.sources.design_snapshot == p.parent / "design.json"
    assert c.auth.storage_state == p.parent / "auth.json"


def test_sample_config_is_valid():
    ProjectConfig.model_validate(yaml.safe_load(SAMPLE_CONFIG))


def test_cli_init_and_validate(tmp_path, capsys):
    assert main(["init", str(tmp_path / "p")]) == 0
    assert main(["init", str(tmp_path / "p")]) == 1  # 덮어쓰지 않음
    assert main(["validate", str(tmp_path / "p" / "config.yaml")]) == 0
    assert "설정 OK: sample" in capsys.readouterr().out


def test_cli_validate_reports_errors(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nbase_url: ftp://x\nscreens: []\n", encoding="utf-8")
    assert main(["validate", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "설정 검증 실패" in out and "base_url" in out
    assert main(["validate", str(tmp_path / "none.yaml")]) == 2


def test_step_validation():
    ok = _cfg(screens=[{"id": "a", "name": "1", "url": "/", "steps": [
        {"action": "click", "role": "button", "name": "추가"}, {"action": "fill", "selector": "#n", "value_env": "QA_USER"}]}])
    assert len(ok.screens[0].steps) == 2
    bad_steps = [
        {"action": "click"},  # 대상 없음
        {"action": "click", "selector": "#a", "text": "a"},  # 대상 둘
        {"action": "fill", "selector": "#a"},  # 값 없음
        {"action": "fill", "selector": "#a", "value": "x", "value_env": "X"},
        {"action": "fill", "selector": "#a", "value_env": "not valid"},
        {"action": "wait", "ms": 60000},
        {"action": "goto"},
        {"action": "goto", "url": "https://real-shop.com/cart"},  # 허용 도메인 밖
        {"action": "click", "text": "결제", "allow_state_change": True},  # read_only=true에서 허용 불가
        {"action": "hover", "selector": "#a"},  # 모르는 동작
    ]
    for st in bad_steps:
        with pytest.raises(ValidationError):
            _cfg(screens=[{"id": "a", "name": "1", "url": "/", "steps": [st]}])
    assert _cfg(safety={"read_only": False}, screens=[{"id": "a", "name": "1", "url": "/", "steps": [
        {"action": "click", "text": "결제", "allow_state_change": True}]}])


def test_cli_reports_yaml_syntax_error(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: [x\n", encoding="utf-8")
    assert main(["validate", str(bad)]) == 2
    assert main(["figma-snapshot", str(bad), "--out", str(tmp_path / "o.json")]) == 2
    assert "YAML" in capsys.readouterr().out and not (tmp_path / "o.json").exists()

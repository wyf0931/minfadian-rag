"""UI 运行时配置（app/settings.py）单测：落盘/权限/坏 JSON/脱敏/校验/覆盖优先级。

全部使用 ``tmp_path``，**不读写**仓库内 ``.omatelier/``；任何断言都不含 key 明文。
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from app.config import Config
from app.settings import (
    FIELDS,
    RuntimeSettings,
    apply_runtime_settings,
    clear_runtime_settings,
    load_runtime_settings,
    mask_config,
    mask_key,
    parse_settings_update,
    save_runtime_settings,
)

FAKE_KEY = "sk-unit-test-0123456789abcdef"


def _cfg(**kw: Any) -> Config:
    fields: dict[str, Any] = {
        "api_key": "",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
    }
    fields.update(kw)
    return Config(**fields)


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


# --------------------------------------------------------------------------- #
# 落盘 / 读回 / 权限
# --------------------------------------------------------------------------- #
def test_roundtrip_and_0600(tmp_path: Path) -> None:
    p = tmp_path / "sub" / "ui_settings.json"
    assert save_runtime_settings({"model": "deepseek-flash", "api_key": FAKE_KEY}, p) is True
    assert p.exists()
    assert _mode(p) == 0o600, oct(_mode(p))

    loaded = load_runtime_settings(p)
    assert loaded is not None
    assert loaded["model"] == "deepseek-flash"
    assert loaded["api_key"] == FAKE_KEY
    assert set(loaded) <= set(FIELDS)


def test_roundtrip_via_runtime_settings_dataclass(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    rs = RuntimeSettings(base_url="https://example.test/v1", max_tokens=512, temperature=0.3)
    assert save_runtime_settings(rs, p) is True
    data = load_runtime_settings(p) or {}
    assert data["base_url"] == "https://example.test/v1"
    assert data["max_tokens"] == 512
    assert data["temperature"] == 0.3


def test_unknown_keys_are_dropped_and_merge_keeps_old(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    save_runtime_settings({"model": "m1", "bogus": "x"}, p)
    save_runtime_settings({"temperature": 0.5}, p)  # merge=True 默认
    data = load_runtime_settings(p) or {}
    assert data == {"model": "m1", "temperature": 0.5}


def test_empty_string_does_not_overwrite(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    save_runtime_settings({"model": "m1", "api_key": FAKE_KEY}, p)
    save_runtime_settings({"model": "  ", "api_key": ""}, p)
    data = load_runtime_settings(p) or {}
    assert data["model"] == "m1"
    assert data["api_key"] == FAKE_KEY


def test_zero_values_are_stored(tmp_path: Path) -> None:
    """0 / 0.0 是有效值（0 = 不发送 max_tokens），不能被当空值丢掉。"""
    p = tmp_path / "ui.json"
    save_runtime_settings({"max_tokens": 0, "temperature": 0.0}, p)
    data = load_runtime_settings(p) or {}
    assert data["max_tokens"] == 0
    assert data["temperature"] == 0.0


def test_clear_runtime_settings_is_idempotent(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    save_runtime_settings({"model": "m1"}, p)
    assert clear_runtime_settings(p) is True
    assert not p.exists()
    assert clear_runtime_settings(p) is True  # 不存在也算成功


# --------------------------------------------------------------------------- #
# 读失败必须静默
# --------------------------------------------------------------------------- #
def test_bad_json_returns_none(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    p.write_text("{not json", encoding="utf-8")
    assert load_runtime_settings(p) is None


def test_non_object_json_returns_none(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    p.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert load_runtime_settings(p) is None


def test_missing_file_returns_none(tmp_path: Path) -> None:
    assert load_runtime_settings(tmp_path / "nope.json") is None


def test_apply_with_no_file_returns_same_cfg(tmp_path: Path) -> None:
    cfg = _cfg()
    assert apply_runtime_settings(cfg, None, tmp_path / "nope.json") is cfg


# --------------------------------------------------------------------------- #
# 脱敏：不含明文、不含前缀
# --------------------------------------------------------------------------- #
def test_mask_key_never_leaks(tmp_path: Path) -> None:
    masked = mask_key(FAKE_KEY)
    assert FAKE_KEY not in masked
    assert FAKE_KEY[:6] not in masked  # 不给前缀
    assert "****" in masked
    assert f"len={len(FAKE_KEY)}" in masked
    assert mask_key("") == "(未设置)"
    assert mask_key(None) == "(未设置)"


def test_mask_config_never_leaks_key() -> None:
    cfg = _cfg(api_key=FAKE_KEY, extra={"top_p": 0.9})
    masked = mask_config(cfg)
    assert FAKE_KEY not in masked
    assert FAKE_KEY[:6] not in masked
    assert "top_p" in masked  # 键名可以有，值不行
    assert "max_tokens" in masked and "temperature" in masked


def test_runtime_settings_repr_hides_key() -> None:
    rs = RuntimeSettings(api_key=FAKE_KEY)
    assert FAKE_KEY not in repr(rs)


# --------------------------------------------------------------------------- #
# parse_settings_update：非法输入进 errors，且不崩
# --------------------------------------------------------------------------- #
def test_parse_valid_panel_dict() -> None:
    settings, errors, warnings = parse_settings_update(
        {
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "",
            "model": "deepseek-flash",
            "max_input_tokens": 8000,
            "max_tokens": 512,
            "temperature": 0.3,
            "extra_json": '{"top_p": 0.9}',
        }
    )
    assert errors == []
    assert warnings == []
    assert settings.base_url == "https://api.deepseek.com/v1"
    assert not settings.api_key  # 留空 = 不覆盖（空串/None 均可）
    assert settings.max_tokens == 512
    assert settings.temperature == 0.3
    assert settings.extra == {"top_p": 0.9}


def test_parse_bad_base_url() -> None:
    _, errors, _ = parse_settings_update({"base_url": "api.deepseek.com/v1"})
    assert errors and "base_url" in errors[0]


def test_parse_bad_json_extra() -> None:
    settings, errors, _ = parse_settings_update({"extra_json": "{oops"})
    assert errors
    assert settings.extra == {}


def test_parse_non_object_extra() -> None:
    _, errors, _ = parse_settings_update({"extra_json": "[1,2]"})
    assert errors


def test_parse_non_scalar_extra() -> None:
    settings, errors, _ = parse_settings_update({"extra_json": '{"top_p": {"a": 1}, "ok": 1}'})
    assert errors
    assert "top_p" in errors[0]
    assert settings.extra == {"ok": 1}  # 非法键被剔除，合法键保留


def test_parse_bad_types() -> None:
    settings, errors, _ = parse_settings_update(
        {"max_input_tokens": "abc", "max_tokens": "x", "temperature": "hot"}
    )
    assert len(errors) == 3
    assert settings.max_input_tokens is None
    assert settings.max_tokens is None
    assert settings.temperature is None


def test_parse_clamps_and_warns() -> None:
    settings, errors, warnings = parse_settings_update(
        {"max_input_tokens": 999999, "max_tokens": -5, "temperature": 3}
    )
    assert errors == []
    assert settings.max_input_tokens == 32000
    assert settings.max_tokens == 0
    assert settings.temperature == 1.0
    assert len(warnings) == 3


def test_parse_none_and_empty_does_not_crash() -> None:
    settings, errors, warnings = parse_settings_update(None)
    assert (errors, warnings) == ([], [])
    assert settings.as_dict()["base_url"] is None
    assert parse_settings_update({})[0].model is None


def test_parse_slider_float_to_int() -> None:
    """chainlit Slider 回传 float；整数型字段要能安全取整。"""
    settings, errors, _ = parse_settings_update({"max_tokens": 512.0, "max_input_tokens": 8000.4})
    assert errors == []
    assert settings.max_tokens == 512
    assert settings.max_input_tokens == 8000


# --------------------------------------------------------------------------- #
# apply_runtime_settings：优先级与「0 生效」
# --------------------------------------------------------------------------- #
def test_apply_overrides_cfg() -> None:
    cfg = _cfg(max_tokens=0, temperature=0.2)
    out = apply_runtime_settings(
        cfg,
        {"api_key": FAKE_KEY, "model": "m2", "base_url": "https://x.test/v1", "temperature": 0.7},
    )
    assert out is not cfg
    assert out.model == "m2"
    assert out.base_url == "https://x.test/v1"
    assert out.temperature == 0.7
    assert out.mock is False
    assert cfg.model == "deepseek-flash"  # 入参不被修改


def test_apply_empty_key_does_not_override() -> None:
    cfg = _cfg(api_key=FAKE_KEY)
    out = apply_runtime_settings(cfg, {"api_key": "   ", "model": ""})
    assert out.api_key == FAKE_KEY
    assert out.model == cfg.model


def test_apply_zero_values_take_effect() -> None:
    cfg = _cfg(max_tokens=1024, temperature=0.9)
    out = apply_runtime_settings(cfg, {"max_tokens": 0, "temperature": 0.0})
    assert out.max_tokens == 0
    assert out.temperature == 0.0


def test_apply_clamps_out_of_range() -> None:
    cfg = _cfg()
    out = apply_runtime_settings(cfg, {"max_tokens": 10**9, "temperature": -1, "max_input_tokens": 1})
    assert out.max_tokens == 8192
    assert out.temperature == 0.0
    assert out.max_input_tokens == 2000


def test_apply_merges_extra_with_cfg() -> None:
    cfg = _cfg(extra={"presence_penalty": 0.1})
    out = apply_runtime_settings(cfg, {"extra": {"top_p": 0.9, "bad": [1]}})
    assert out.extra == {"presence_penalty": 0.1, "top_p": 0.9}


def test_apply_from_runtime_settings_and_disk(tmp_path: Path) -> None:
    p = tmp_path / "ui.json"
    save_runtime_settings({"model": "disk-model", "max_tokens": 256}, p)
    out = apply_runtime_settings(_cfg(), None, p)
    assert out.model == "disk-model"
    assert out.max_tokens == 256

    out2 = apply_runtime_settings(_cfg(), RuntimeSettings(model="obj-model"), p)
    assert out2.model == "obj-model"


def test_apply_ignores_bad_temperature_type() -> None:
    cfg = _cfg(temperature=0.2)
    out = apply_runtime_settings(cfg, {"temperature": "hot"})
    assert out.temperature == 0.2

"""UI 运行时配置（纯函数 + 无 UI 依赖，便于离线单测）。

优先级：**UI 运行时配置 > 环境变量 / .env**（见 HANDBOOK §2.2）。

- 落盘位置：``<repo>/.omatelier/ui_settings.json``（目录/文件均已 gitignore）。
- 文件权限 ``0600``，写入为「写 tmp → os.replace」原子替换。
- 任何日志/异常/摘要都**不得**出现 key 明文或前缀；对外只允许 ``len=N tail ****``。
- ``load_runtime_settings()`` 永不抛异常（坏 JSON / 权限问题 → 返回 ``None`` 并保持静默）。

本模块只做「读/写/校验/覆盖」，不依赖 chainlit，也不依赖 openai。
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT, Config

# 运行时配置落盘路径（.omatelier/ 已在 .gitignore）
RUNTIME_SETTINGS_PATH = PROJECT_ROOT / ".omatelier" / "ui_settings.json"

# UI 字段名（与 chainlit InputWidget.id 一致）
FIELDS = (
    "base_url",
    "api_key",
    "model",
    "max_input_tokens",
    "max_tokens",
    "temperature",
    "extra",
)

# 合法区间（与 .chainlit 设置面板的滑块一致）
MAX_INPUT_TOKENS_RANGE = (2000, 32000)
MAX_TOKENS_RANGE = (0, 8192)
TEMPERATURE_RANGE = (0.0, 1.0)

_SCALAR_TYPES = (bool, int, float, str)


@dataclass(frozen=True)
class RuntimeSettings:
    """已校验的运行时覆盖项。``api_key`` 不参与 repr（防泄漏）。"""

    base_url: str | None = None
    api_key: str = field(default="", repr=False)
    model: str | None = None
    max_input_tokens: int | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """可落盘表示（**含** api_key；调用方负责不打印）。"""
        return {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "max_input_tokens": self.max_input_tokens,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "extra": dict(self.extra),
        }


# --------------------------------------------------------------------------- #
# 脱敏
# --------------------------------------------------------------------------- #
def mask_key(key: str | None) -> str:
    """只返回长度与占位，**绝不**返回明文或前缀。"""
    n = len((key or "").strip())
    if n == 0:
        return "(未设置)"
    return f"len={n} tail ****"


def mask_config(cfg: Config) -> str:
    """一行脱敏摘要（可直接贴到 UI / 日志）。"""
    extra_keys = ",".join(sorted(k for k in (cfg.extra or {}))) or "-"
    return (
        f"base_url={cfg.base_url} model={cfg.model} "
        f"max_input_tokens={cfg.max_input_tokens} max_tokens={cfg.max_tokens} "
        f"temperature={cfg.temperature} extra={extra_keys} key={mask_key(cfg.api_key)}"
    )


# --------------------------------------------------------------------------- #
# 读 / 写 / 清空（永不抛异常）
# --------------------------------------------------------------------------- #
def _coerce_path(path: Path | str | None) -> Path:
    return Path(path) if path is not None else RUNTIME_SETTINGS_PATH


def load_runtime_settings(path: Path | str | None = None) -> dict[str, Any] | None:
    """读取运行时配置；坏 JSON / 不可读 / 非对象 → ``None``（静默，不打印内容）。"""
    p = _coerce_path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _storable(value: Any) -> bool:
    """空串/None 视为「不覆盖」；0 与 {} 是有效值。"""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def save_runtime_settings(
    values: dict[str, Any] | RuntimeSettings,
    path: Path | str | None = None,
    *,
    merge: bool = True,
) -> bool:
    """原子写入 ``0600`` 的 JSON；失败返回 ``False``（不抛异常，不打印值）。"""
    p = _coerce_path(path)
    payload = values.as_dict() if isinstance(values, RuntimeSettings) else dict(values)
    data: dict[str, Any] = {}
    if merge:
        existing = load_runtime_settings(p)
        if existing:
            data.update({k: v for k, v in existing.items() if k in FIELDS and _storable(v)})
    data.update({k: v for k, v in payload.items() if k in FIELDS and _storable(v)})

    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p.parent, 0o700)
        except OSError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
        os.chmod(p, 0o600)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def clear_runtime_settings(path: Path | str | None = None) -> bool:
    """删除运行时配置文件；本来就不存在也算成功。"""
    p = _coerce_path(path)
    try:
        p.unlink(missing_ok=True)
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# 校验（纯函数：UI 输入 → 覆盖项 + 人类可读错误）
# --------------------------------------------------------------------------- #
def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value)) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(round(float(text)))
        except ValueError:
            return None
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        v = float(value)
        return v if math.isfinite(v) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            v = float(text)
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    return None


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def parse_settings_update(
    raw: dict[str, Any] | None,
) -> tuple[RuntimeSettings, list[str], list[str]]:
    """把设置面板的原始 dict 解析为 ``(RuntimeSettings, errors, warnings)``。

    只有显式提供的字段才会覆盖；``api_key`` 留空 = 沿用现有配置/文件值。
    非法 JSON / 非法类型 → 进 ``errors``（调用方必须拒绝保存并提示，不能崩）。
    """
    raw = dict(raw or {})
    errors: list[str] = []
    warnings: list[str] = []

    base_url = str(raw.get("base_url") or "").strip()
    if base_url and not (base_url.startswith("http://") or base_url.startswith("https://")):
        errors.append("base_url 必须以 http:// 或 https:// 开头")
        base_url = ""

    model = str(raw.get("model") or "").strip()

    max_input_tokens: int | None = None
    if raw.get("max_input_tokens") not in (None, ""):
        val = _as_int(raw.get("max_input_tokens"))
        if val is None:
            errors.append("max_input_tokens 必须是整数（2000–32000）")
        else:
            lo, hi = MAX_INPUT_TOKENS_RANGE
            clamped = int(_clamp(val, lo, hi))
            if clamped != val:
                warnings.append(f"max_input_tokens 已夹取到 {clamped}（合法区间 {lo}–{hi}）")
            max_input_tokens = clamped

    max_tokens: int | None = None
    if raw.get("max_tokens") not in (None, ""):
        val = _as_int(raw.get("max_tokens"))
        if val is None:
            errors.append("max_tokens 必须是整数（0–8192，0 = 不发送该参数）")
        else:
            lo, hi = MAX_TOKENS_RANGE
            clamped = int(_clamp(val, lo, hi))
            if clamped != val:
                warnings.append(f"max_tokens 已夹取到 {clamped}（合法区间 {lo}–{hi}）")
            max_tokens = clamped

    temperature: float | None = None
    if raw.get("temperature") not in (None, ""):
        val = _as_float(raw.get("temperature"))
        if val is None:
            errors.append("temperature 必须是 0–1 的数字")
        else:
            lo, hi = TEMPERATURE_RANGE
            clamped = round(_clamp(val, lo, hi), 2)
            if clamped != round(val, 2):
                warnings.append(f"temperature 已夹取到 {clamped}（合法区间 {lo}–{hi}）")
            temperature = clamped

    extra: dict[str, Any] = {}
    extra_raw = raw.get("extra_json")
    if isinstance(extra_raw, dict):
        extra = extra_raw
    elif extra_raw not in (None, ""):
        text = str(extra_raw).strip()
        if text:
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                errors.append("extra_json 不是合法 JSON（必须是 JSON 对象，如 {\"top_p\": 0.9}）")
                parsed = None
            if parsed is not None and not isinstance(parsed, dict):
                errors.append("extra_json 必须是 JSON 对象（不能是数组/字符串/数字）")
            elif isinstance(parsed, dict):
                extra = parsed
    if extra:
        bad = [k for k, v in extra.items() if not isinstance(v, _SCALAR_TYPES)]
        if bad:
            errors.append(
                "extra_json 仅支持标量值（字符串/数字/布尔），非法键：" + ", ".join(sorted(bad))
            )
            extra = {k: v for k, v in extra.items() if isinstance(v, _SCALAR_TYPES)}

    api_key = str(raw.get("api_key") or "").strip()

    settings = RuntimeSettings(
        base_url=base_url or None,
        api_key=api_key,
        model=model or None,
        max_input_tokens=max_input_tokens,
        max_tokens=max_tokens,
        temperature=temperature,
        extra={k: v for k, v in extra.items() if isinstance(v, _SCALAR_TYPES)},
    )
    return settings, errors, warnings


# --------------------------------------------------------------------------- #
# 覆盖到 Config
# --------------------------------------------------------------------------- #
def apply_runtime_settings(
    cfg: Config,
    settings: RuntimeSettings | dict[str, Any] | None = None,
    path: Path | str | None = None,
) -> Config:
    """返回叠加了运行时配置的新 ``Config``（不修改入参）。

    - ``settings is None`` → 自动从磁盘读取（读不到就原样返回 ``cfg``）。
    - 空字符串 / ``None`` 字段**不覆盖**，因此留空 api_key = 沿用现有配置/文件值。
    """
    if settings is None:
        settings = load_runtime_settings(path)
        if not settings:
            return cfg
    if isinstance(settings, RuntimeSettings):
        data: dict[str, Any] = settings.as_dict()
    else:
        data = dict(settings)

    overrides: dict[str, Any] = {}
    for key in ("base_url", "model", "api_key"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            overrides[key] = val.strip()

    max_input_tokens = _as_int(data.get("max_input_tokens"))
    if max_input_tokens is not None:
        lo, hi = MAX_INPUT_TOKENS_RANGE
        overrides["max_input_tokens"] = int(_clamp(max_input_tokens, lo, hi))

    max_tokens = _as_int(data.get("max_tokens"))
    if max_tokens is not None:
        lo, hi = MAX_TOKENS_RANGE
        overrides["max_tokens"] = int(_clamp(max_tokens, lo, hi))

    temperature = _as_float(data.get("temperature"))
    if temperature is not None:
        lo, hi = TEMPERATURE_RANGE
        overrides["temperature"] = round(_clamp(temperature, lo, hi), 2)

    extra_raw = data.get("extra")
    if isinstance(extra_raw, dict):
        merged = dict(cfg.extra or {})
        merged.update(
            {k: v for k, v in extra_raw.items() if isinstance(v, _SCALAR_TYPES)}
        )
        overrides["extra"] = merged

    if not overrides:
        return cfg
    return dataclasses.replace(cfg, **overrides)

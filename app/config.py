"""集中配置：仅从环境变量读取，任何密钥都不落盘、不打印。

对应 USER_STORIES.md §7.5 环境变量清单。缺失 ``DEEPSEEK_API_KEY`` 即进入 Mock 模式。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "index" / "minfadian.db"
STRUCTURED_DIR = PROJECT_ROOT / "data" / "court-233181" / "structured"


def _load_dotenv() -> None:
    """极简 .env 加载（无第三方依赖）。不覆盖已存在的真实环境变量。"""
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists():
        return
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        # .env 不可读不影响运行
        pass


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    """布尔开关：1/true/yes/on 为真，0/false/no/off/空为假；无法识别时取默认值。"""
    raw = os.getenv(name)
    if raw is None:
        return default
    val = raw.strip().lower()
    if val == "":
        return default
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    """进程级配置快照。``from_env()`` 之外不要直接构造。"""

    api_key: str = field(default="", repr=False)
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-flash"
    retriever_backend: str = "bm25"
    max_agent_steps: int = 6
    top_k: int = 5
    # Round-3 混合检索（ADR-09/10）：支持度有界 [0,1]，故阈值可跨查询比较。
    rel_ratio: float = 1.35  # top 至少是"该查询在候选集平均支持度"的几倍
    abs_floor: float = 0.03  # 绝对下限：低于此值判 no_hit（支持度有界 0–1）
    # 旧的 BM25 绝对阈值：默认 0 表示关闭；保留用于故障演练/回归（QD-02）
    refuse_threshold: float = 0.0
    # 覆盖率仅用于重排，不再作为拒答开关；保留字段兼容旧配置
    min_relevance_coverage: float = 0.0
    db_path: Path = DEFAULT_DB_PATH
    # 生成参数（与旧版硬编码值逐位一致：temperature=0.2、不传 max_tokens）
    max_tokens: int = 0  # 补全上限；0 = 不发送该参数
    temperature: float = 0.2
    # 真流式开关（R5）：默认开；provider 不支持 stream 或流式失败时自动回退非流式。
    # 仅影响「生成过程如何呈现」，不参与任何门禁/阈值/评测口径。
    llm_stream: bool = True
    max_input_tokens: int = 8000
    extra: dict = field(default_factory=dict)

    @property
    def mock(self) -> bool:
        """无 key → Mock 模式。"""
        return not bool(self.api_key.strip())

    @property
    def mode(self) -> str:
        return "mock" if self.mock else "live"

    @classmethod
    def from_env(cls, *, load_dotenv: bool = True) -> Config:
        if load_dotenv:
            _load_dotenv()
        db_raw = os.getenv("DB_PATH", "").strip()
        db_path = Path(db_raw) if db_raw else DEFAULT_DB_PATH
        if not db_path.is_absolute():
            db_path = PROJECT_ROOT / db_path
        return cls(
            api_key=os.getenv("DEEPSEEK_API_KEY", "").strip(),
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1").strip()
            or "https://api.deepseek.com/v1",
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip() or "deepseek-flash",
            retriever_backend=os.getenv("RETRIEVER_BACKEND", "bm25").strip() or "bm25",
            max_agent_steps=_env_int("MAX_AGENT_STEPS", 6),
            top_k=_env_int("TOP_K", 5),
            rel_ratio=_env_float("REL_RATIO", 1.35),
            abs_floor=_env_float("ABS_FLOOR", 0.03),
            refuse_threshold=_env_float("REFUSE_THRESHOLD", 0.0),
            min_relevance_coverage=_env_float("REFUSE_MIN_COVERAGE", 0.0),
            db_path=db_path,
            max_input_tokens=_env_int("MAX_INPUT_TOKENS", 8000),
            max_tokens=_env_int("MAX_TOKENS", 0),
            temperature=_env_float("TEMPERATURE", 0.2),
            llm_stream=_env_bool("LLM_STREAM", True),
        )


def get_config() -> Config:
    return Config.from_env()


# 已实现的检索后端。ADR-03：vector/hybrid 仅是扩展点，必须**显式**报错，不静默降级。
SUPPORTED_BACKENDS = ("bm25",)


def validate_backend(cfg: Config) -> None:
    """启动/首次调用时的后端校验：不支持的后端直接抛错，避免用户看到"未检索到"。"""
    backend = (cfg.retriever_backend or "bm25").lower()
    if backend not in SUPPORTED_BACKENDS:
        raise RuntimeError(
            f"RETRIEVER_BACKEND={backend!r} 未实现：当前仅支持 {', '.join(SUPPORTED_BACKENDS)}。"
            "请改回 bm25（向量后端仅是 Retriever Protocol 扩展点，见 ADR-03），不静默降级。"
        )

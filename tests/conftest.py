"""pytest 共享夹具：离线、无网络、无真实 key。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Config  # noqa: E402
from app.index import build  # noqa: E402


@pytest.fixture(scope="session")
def built_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("idx") / "minfadian.db"
    build(db, verbose=False)
    return db


@pytest.fixture
def cfg(built_db):
    return Config(
        api_key="",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-flash",
        retriever_backend="bm25",
        max_agent_steps=6,
        top_k=5,
        # ADR-10：生产默认关闭 BM25 绝对阈值（0 = 关闭）；相关性由
        # "绝对下限 + 相对可分性"双条件判定，阈值仅保留为故障演练入口。
        refuse_threshold=0.0,
        db_path=built_db,
    )

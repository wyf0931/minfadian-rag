"""QA_SMOKE_R4 O-1 回归：``scripts/smoke_cli.py --mock`` 必须强制离线。

缺陷：仓库存在真实 ``.env``（``DEEPSEEK_API_KEY``）时，smoke_cli 会走 live 并
发起真实 API 调用。``--mock`` 显式强制离线（等价于清空 key），默认行为不变。
全部断言离线：``run_turn`` 被 monkeypatch 掉，不联网、不建索引。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts import smoke_cli


class _FakeTrace:
    steps: list = []


@pytest.fixture
def fake_run_turn(monkeypatch: pytest.MonkeyPatch):
    """替换 run_turn，记录 cfg.mode，返回合法 answer dict（零网络）。"""
    seen: dict[str, object] = {}

    def _run_turn(query: str, cfg=None):
        seen["query"] = query
        seen["mode"] = cfg.mode if cfg is not None else None
        answer = {
            "refused": False,
            "answer_md": "（mock 回答）",
            "steps": 0,
            "citations": [
                {
                    "article_no": 1064,
                    "article_label": "第1064条",
                    "context_header": "第五编 婚姻家庭",
                    "snippet": "夫妻双方共同签名",
                }
            ],
            "declared_ids": None,
            "declared_status": None,
            "error": None,
        }
        return answer, _FakeTrace()

    monkeypatch.setattr(smoke_cli, "run_turn", _run_turn)
    return seen


def test_mock_flag_forces_mock_even_with_env_key(
    monkeypatch: pytest.MonkeyPatch, fake_run_turn: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    # 模拟「仓库 .env 里存在真实 key」：环境变量已设置（.env 不会覆盖已存在的键）
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-a-real-key")

    rc = smoke_cli.main(["smoke_cli.py", "--mock", "夫妻共同债务怎么认定？"])
    out = capsys.readouterr()

    assert rc == 0
    first_line = out.out.splitlines()[0]
    assert first_line.startswith("[mode] MOCK"), first_line
    assert "--mock" in first_line
    assert fake_run_turn["mode"] == "mock"  # 强制 mock 口径
    assert "sk-test-not-a-real-key" not in out.out  # 不打印密钥


def test_default_behaviour_still_auto_detects_live(
    monkeypatch: pytest.MonkeyPatch, fake_run_turn: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """默认行为不变：有 key 即 live（此处 run_turn 已被替身，不联网）。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-a-real-key")

    rc = smoke_cli.main(["smoke_cli.py", "醉驾判几年"])
    out = capsys.readouterr()

    assert rc == 0
    assert out.out.splitlines()[0].startswith("[mode] LIVE")
    assert fake_run_turn["mode"] == "live"
    assert fake_run_turn["query"] == "醉驾判几年"


def test_mock_flag_keeps_multiword_query(
    monkeypatch: pytest.MonkeyPatch, fake_run_turn: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    rc = smoke_cli.main(["smoke_cli.py", "--mock", "夫妻", "共同债务"])
    out = capsys.readouterr()
    assert rc == 0
    assert fake_run_turn["query"] == "夫妻 共同债务"
    assert fake_run_turn["mode"] == "mock"
    assert out.out.splitlines()[0].startswith("[mode] MOCK")


def test_help_mentions_mock_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    rc = smoke_cli.main(["smoke_cli.py", "--help"])
    out = capsys.readouterr()
    assert rc == 0
    assert "--mock" in out.out
    assert "强制离线" in out.out


def test_missing_query_prints_usage(capsys: pytest.CaptureFixture[str]) -> None:
    rc = smoke_cli.main(["smoke_cli.py", "--mock"])
    out = capsys.readouterr()
    assert rc == 2
    assert "--mock" in out.err


def test_trace_rendering_survives_empty_steps(
    capsys: pytest.CaptureFixture[str], monkeypatch
) -> None:
    """纯 smoke：步骤为空时的日志分支不应抛错（不触发 run_turn 的真实实现）。"""
    monkeypatch.setattr(
        smoke_cli,
        "run_turn",
        lambda q, cfg=None: (
            {
                "refused": True,
                "answer_md": "（拒答）",
                "steps": 0,
                "citations": [],
                "declared_ids": [],
                "declared_status": "refused",
                "error": None,
            },
            SimpleNamespace(steps=[]),
        ),
    )
    rc = smoke_cli.main(["smoke_cli.py", "--mock", "域外问题"])
    out = capsys.readouterr()
    assert rc == 0
    assert "(无工具调用)" in out.out

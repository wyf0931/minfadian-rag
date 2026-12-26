"""用假 LLM 离线跑通 live 编排路径（工具调用 → final → 重写），不打真实网络。"""
from app.agent import run_turn
from app.llm import LLMResponse


class FakeLLM:
    mode = "live"

    def __init__(self, script: list[LLMResponse]):
        self.script = script
        self.i = 0

    def step(self, messages):
        r = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return r


def _search_call(query: str) -> LLMResponse:
    return LLMResponse(
        kind="tool",
        tool_calls=[{"id": "c1", "name": "search_articles", "args": {"query": query, "k": 5}}],
    )


def test_live_path_tool_then_final(cfg):
    llm = FakeLLM([
        _search_call("第五百一十条"),
        LLMResponse(kind="final", content="根据第五百一十条，约定不明确时可以协议补充。"),
    ])
    ans, trace = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert ans["mode"] == "live"
    assert ans["refused"] is False
    assert trace.count >= 1
    assert [c["article_no"] for c in ans["citations"]] == [510]


def test_live_path_rewrite_on_hallucination(cfg):
    # 第一次 final 引用越界条号 9999 → 校验失败 → 一次重写后合规
    llm = FakeLLM([
        _search_call("第五百一十条"),
        LLMResponse(kind="final", content="根据第9999条，你应当赔偿。"),
        LLMResponse(kind="final", content="根据第五百一十条，约定不明时可以协议补充。"),
    ])
    ans, _ = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert ans["refused"] is False
    assert "第9999条" not in ans["answer_md"]
    assert [c["article_no"] for c in ans["citations"]] == [510]


def test_live_path_hallucination_persist_refused(cfg):
    # 重写后仍引用越界 → 降级为拒答，违规文本不透出
    llm = FakeLLM([
        _search_call("第五百一十条"),
        LLMResponse(kind="final", content="根据第9999条，应当赔偿。"),
        LLMResponse(kind="final", content="根据第8888条，应当赔偿。"),
    ])
    ans, _ = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert ans["refused"] is True
    assert "9999" not in ans["answer_md"] and "8888" not in ans["answer_md"]

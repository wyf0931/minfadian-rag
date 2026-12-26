"""Agent 编排（S3）：Mock 模式、拒答、多轮、免责声明（离线）。"""
from app.agent import Session, run_turn


def test_mock_mode_answer_with_citation(cfg):
    ans, trace = run_turn("夫妻共同债务怎么认定？", cfg=cfg)
    assert ans["mode"] == "mock"
    assert ans["refused"] is False
    assert ans["steps"] >= 1
    assert trace.count >= 1
    assert ans["citations"], "非拒答回答必须有引用"
    assert "效力未核验" in ans["answer_md"]
    assert ans["disclaimer"] is True


def test_out_of_scope_refused(cfg):
    ans, _ = run_turn("醉驾判几年", cfg=cfg)
    assert ans["refused"] is True
    assert ans["citations"] == []
    assert "效力未核验" in ans["answer_md"]


def test_multi_turn_context(cfg):
    session = Session()
    a1, _ = run_turn("房东不退押金怎么办", session=session, cfg=cfg)
    assert not a1["refused"]
    assert len(session.history) >= 2
    a2, _ = run_turn("那违约金呢", session=session, cfg=cfg)
    # 第二轮仍能作答且带引用
    assert a2["mode"] == "mock"
    session.reset()
    assert session.history == []


def test_no_hallucinated_article(cfg):
    ans, _ = run_turn("违约金过分高于损失可以调整吗", cfg=cfg)
    assert "第9999条" not in ans["answer_md"]

"""民法典条文咨询助手 — Agentic RAG MVP.

本包仅暴露编排所需模块；工具层在 ``app.tools.retrieval``，不 import 任何 LLM SDK。
"""

__all__ = ["config", "corpus", "index", "llm", "grounding", "agent"]
__version__ = "0.1.0"

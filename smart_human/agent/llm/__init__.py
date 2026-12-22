"""LLM layer (BUILD_PLAN §5): provider interface, Gemini on Vertex, a scripted mock, the agent loop and roles."""
from smart_human.agent.llm.base import Provider, Response, SearchResult


def open_provider(cfg):
    if cfg.llm == "gemini":
        from smart_human.agent.llm.vertex_gemini import GeminiProvider
        return GeminiProvider(project=cfg.project, location=cfg.location, model=cfg.model)
    if cfg.llm == "mock":
        from smart_human.agent.llm.mock import MockProvider
        return MockProvider.from_file(cfg.llm_script) if cfg.llm_script else MockProvider({})
    if cfg.llm in ("", "none"):
        return None
    raise ValueError(f"unknown llm provider {cfg.llm!r} (gemini | mock | none)")


__all__ = ["Provider", "Response", "SearchResult", "open_provider"]

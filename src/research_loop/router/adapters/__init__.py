"""Provider adapters."""

from research_loop.router.adapters.gemini import GeminiAdapter
from research_loop.router.adapters.openai_compat import OpenAICompatibleAdapter

__all__ = ["GeminiAdapter", "OpenAICompatibleAdapter"]

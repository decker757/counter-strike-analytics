"""LLM integration — Ollama-powered explanations, narratives, and chat."""

from .client import LLMClient
from .prompts import (
    COACH_SYSTEM_PROMPT,
    EXPLAIN_INTENT_PROMPT,
    ROUND_NARRATIVE_PROMPT,
)
from .state_serializer import GameStateSerializer

__all__ = [
    "COACH_SYSTEM_PROMPT",
    "EXPLAIN_INTENT_PROMPT",
    "ROUND_NARRATIVE_PROMPT",
    "GameStateSerializer",
    "LLMClient",
]

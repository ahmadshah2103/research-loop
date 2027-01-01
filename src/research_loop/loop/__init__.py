"""Surprise-driven cognitive loop with a mandatory prior-art gate."""

from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.jsonutil import extract_json_object, strip_code_fences
from research_loop.loop.schemas import (
    Analogy,
    AnalogySchemaError,
    ExploreOutput,
    FalsifyOutput,
    TargetOutput,
    parse_analogies,
)

__all__ = [
    "Analogy",
    "AnalogySchemaError",
    "CognitiveLoop",
    "ExploreOutput",
    "FalsifyOutput",
    "TargetOutput",
    "extract_json_object",
    "parse_analogies",
    "strip_code_fences",
]

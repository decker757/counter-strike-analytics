"""Intent prediction — rule-based and ML-powered player intent forecasting.

Phase A: RuleBasedIntentPredictor (zone graph + velocity extrapolation)
Phase B: IntentTransformer (PyTorch sequence model, trained on demo data)
Phase C: LLM integration (Ollama-powered explanations and chat)
"""

from .inference import IntentInference
from .model import IntentTransformer
from .rule_predictor import RuleBasedIntentPredictor
from .trainer import IntentTrainer
from .zone_graph import MapZoneGraph

__all__ = [
    "IntentInference",
    "IntentTrainer",
    "IntentTransformer",
    "MapZoneGraph",
    "RuleBasedIntentPredictor",
]

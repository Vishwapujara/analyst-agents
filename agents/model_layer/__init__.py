"""The model layer (step 2.0): the one way every agent calls a model.

    from agents.model_layer import complete
    response = complete("analyst", messages, run_id="r1", step="write_code")

Which provider and model is used comes from config/models.yaml (NFR-23).
Every call is logged with provider, model, tokens, cost and time.
"""

from agents.model_layer.calls import CallLog, CallRecord, call_log
from agents.model_layer.client import ModelError, ModelResponse, ToolCall, complete
from agents.model_layer.config import ConfigError, ModelSettings, resolve

__all__ = [
    "complete", "ModelResponse", "ToolCall", "ModelError",
    "resolve", "ModelSettings", "ConfigError",
    "CallLog", "CallRecord", "call_log",
]

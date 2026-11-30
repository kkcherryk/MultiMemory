"""Turns a Pydantic model into the JSON schema that LLM providers accept."""

from typing import Any

from pydantic import BaseModel


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Our Pydantic schema, reduced to what strict JSON modes accept.

    Limits such as max length are dropped here, but Pydantic still enforces them on the reply.
    """
    schema = model.model_json_schema()
    unsupported = {
        "title",
        "default",
        "format",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "maxItems",
        "description",
    }

    def clean(node: Any) -> Any:  # noqa: ANN401  JSON really can be any type
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key in ("properties", "$defs"):  # these keys are names, not schema keywords
                result[key] = {name: clean(child) for name, child in value.items()}
            elif key not in unsupported:
                result[key] = clean(value)
        return result

    cleaned: dict[str, Any] = clean(schema)
    return cleaned

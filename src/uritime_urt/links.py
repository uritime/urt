"""Associate a resource identifier with a temporal value, without dereferencing it."""
from .canonical import reference_uri
from .errors import URTError
from .model import absolute_identifier, normalize


def bind_resource(resource: str, document: dict, *, relation: str = "observed_at") -> dict:
    resource = absolute_identifier(resource)
    doc = normalize(document)
    permitted = {"observed_at": {"instant", "relative"},
                 "valid_during": {"interval"}, "available_during": {"interval"},
                 "scheduled_for": {"instant", "relative", "interval", "rate", "schedule"}}
    if not isinstance(relation, str) or relation not in permitted or doc["kind"] not in permitted[relation]:
        raise URTError("invalid_temporal_link", "Relation and temporal kind are incompatible")
    return {"schema": "urt.resource-time/v1", "resource": resource,
            "when": reference_uri(doc), "relation": relation}


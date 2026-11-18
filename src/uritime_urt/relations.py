"""Allen's thirteen interval relations over nonempty half-open UTC intervals."""
from .errors import URTError
from .model import normalize
from .timeutil import parse_instant


def relate(left: dict, right: dict) -> str:
    left, right = normalize(left), normalize(right)
    if left["kind"] != "interval" or right["kind"] != "interval":
        raise URTError("invalid_relation", "Interval relation requires two intervals")
    a, b = parse_instant(left["start"]), parse_instant(left["end"])
    c, d = parse_instant(right["start"]), parse_instant(right["end"])
    if b < c: return "before"
    if b == c: return "meets"
    if a > d: return "after"
    if a == d: return "met_by"
    if a == c and b == d: return "equals"
    if a == c: return "starts" if b < d else "started_by"
    if b == d: return "finishes" if a > c else "finished_by"
    if a < c and b > d: return "contains"
    if a > c and b < d: return "during"
    return "overlaps" if a < c else "overlapped_by"

#!/usr/bin/env python3
"""Reproducible temporal demo. No worker, GPU, network or external effects."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from uritime_urt import Registry, bind_resource, expand, make_schedule, parse_uri, to_uri
from uritime_urt.timeutil import parse_instant


def main():
    schedule = make_schedule("2026-03-28T09:00:00", "Europe/Warsaw", "FREQ=DAILY;COUNT=3")
    rows = expand(schedule, after=parse_instant("2026-03-28T00:00:00Z"),
                  before=parse_instant("2026-03-31T00:00:00Z"))
    anchor = "urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a"
    relative = {"urt": "1", "kind": "relative", "anchor": anchor, "offset": "PT600S"}
    with tempfile.TemporaryDirectory(prefix="urt-demo-") as directory:
        registry = Registry(Path(directory) / "registry.sqlite")
        reference = registry.put(schedule)
        assert parse_uri(reference, registry=registry) == schedule
        registry.put_anchor(anchor, "2026-11-18T12:00:00Z", evidence="demo-request-accepted")
        anchored = expand(relative, after=parse_instant("2026-11-18T12:00:00Z"),
                          before=parse_instant("2026-11-18T13:00:00Z"), anchors=registry.anchors_for(relative))
    print(json.dumps({
        "demo": "urt/v1", "external_effects": False,
        "schedule": schedule, "reference": reference,
        "warsaw_09_local_across_dst": [row.as_dict() for row in rows],
        "relative_ten_minutes": [row.as_dict() for row in anchored],
        "inline_instant": to_uri({"urt": "1", "kind": "instant", "at": "2026-11-18T14:00:00Z"}, inline=True),
        "resource_link": bind_resource("https://example.org/reports/daily", schedule, relation="scheduled_for"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""Render only validated numeric metrics and protocol identifiers in Actions summaries."""

import json
import math
import re
import sys
from pathlib import Path


def render(data):
    status = str(data.get("status", "unknown"))
    if re.fullmatch(r"[A-Za-z_]{1,32}", status) is None:
        status = "unknown"
    reason = str(data.get("reason", "unknown"))
    if not re.fullmatch(r"[A-Za-z0-9_]{1,100}", reason):
        reason = "see_artifact"
    lines = [
        f"**Comparison: {status}** ({reason}).",
        "",
        "| Case | Native ms A0 / A1 / candidate | Candidate / baseline [95% interval] | Result |",
        "|---|---:|---:|---|",
    ]
    for name, panel in data["panels"].items():
        if not re.fullmatch(r"[a-z0-9_-]{1,64}", name):
            raise ValueError("case")
        metric = panel["metrics"]["native_wall_ns"]
        a0, a1, b = metric["arm_medians"]
        mid, lo, hi = metric["C_over_sqrt_A0A1"]
        if not all(
            isinstance(x, (float, int)) and math.isfinite(x) and x > 0
            for x in (a0, a1, b, mid, lo, hi)
        ):
            raise ValueError("invalid metric")
        gate = metric["gate"]
        if gate not in ("pass", "material_hold", "hold_noise", "inconclusive", "descriptive"):
            raise ValueError("unknown gate")
        lines.append(
            f"| {name} | {a0 / 1e6:.3f} / {a1 / 1e6:.3f} / {b / 1e6:.3f} | "
            f"{mid:.4f} [{lo:.4f}, {hi:.4f}] | {gate} |"
        )
    if not data["panels"]:
        lines.append("\nNo complete timing panel. This is not a performance pass.")
    lines.append(
        "\nArtifact includes native CPU, whole-worker wall, post-exec RSS, raw rows and controls."
    )
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        print(render(json.loads(Path(sys.argv[1]).read_bytes())))
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        print("No validated timing table available; see the benchmark artifact.")

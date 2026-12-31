"""Prespecified optimizer cohort: fixed before freezing the candidate, not a retry.

This module defines measurement design, not the eventual candidate binding.
"""

PROTOCOL = "python-smi-optcycle-real16-onecall-v1"
SENTINEL = "real16-cold-strict"
REPS = 1  # One actual MibCompiler.compile(*sixteen_targets), not one target.
PROFILES = ("full", "incremental")
PANELS = [
    ("tiny-offline-permissive", "primary", 24, True),
    ("tiny-offline-strict", "primary", 12, False),
    ("tiny-warm-permissive", "primary", 12, True),
    ("real16-offline-permissive", "primary", 12, False),
    ("real16-cold-strict", "primary", 12, False),
    ("real16-cold-permissive", "primary", 12, False),
    ("real16-warm-permissive", "descriptive", 6, False),
    ("real16-offline-strict", "descriptive", 6, False),
    ("enum-format-strict", "primary", 12, False),
]


def panels():
    return [
        {"case": c, "kind": k, "blocks": n, "reps": 1, "smoke": s}
        for c, k, n, s in PANELS
    ]


def selected(schedule, profile):
    if profile not in PROFILES or schedule != panels():
        raise ValueError("unknown_or_changed_frozen_measurement_design")
    if profile == "full":
        return schedule
    return [p for p in schedule if p["case"] == SENTINEL]


def incremental_outcome(metrics):
    """Endpoint declared in advance; non-inferiority is not a measured improvement."""
    if set(metrics) != {"native_wall_ns", "native_cpu_ns", "whole_wall_ns", "peak_rss_bytes"}:
        raise ValueError("missing_target_metrics")
    if any(r["gate"] != "pass" for r in metrics.values()):
        return "held"
    if metrics["native_wall_ns"]["C_over_sqrt_A0A1"][2] < 1.0:
        return "supported_native_wall_improvement_on_this_panel"
    return "no_demonstrated_native_wall_improvement"

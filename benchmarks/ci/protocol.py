"""Frozen hosted measurement design; release selection is independent."""

PROTOCOL = "python-smi-native-release-pairs-v2"
SENTINEL = "real16-cold-strict"
REPS = 1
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
    return [dict(case=c, kind=k, blocks=n, smoke=s, reps=1) for c, k, n, s in PANELS]

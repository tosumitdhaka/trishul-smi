"""Linux-only observer and predeclared control evaluator; no timing run on import."""

from __future__ import annotations

import math
import os
import random
import re
import statistics
import time
from pathlib import Path

SEED = 621063
REPS = 4000
TIME_GUARD = 1 / 0.95
RSS_GUARD = 1.10


def _fields(path):
    return {k: int(v) for k, v in (line.split() for line in path.read_text().splitlines())}


def _cgdirs():
    lines = Path("/proc/self/cgroup").read_text().splitlines()
    entries = [line[3:] for line in lines if line.startswith("0::")]
    if len(entries) != 1:
        raise RuntimeError("cgroup_v2_not_visible")
    ours = Path(entries[0])
    if not ours.is_absolute() or ".." in ours.parts:
        raise RuntimeError("ambiguous_cgroup_namespace")
    for row in Path("/proc/self/mountinfo").read_text().splitlines():
        left, right = row.split(" - ", 1)
        if right.split()[0] != "cgroup2":
            continue
        fsroot, mount = map(Path, left.split()[3:5])
        if not ours.is_relative_to(fsroot):
            continue
        d = mount / ours.relative_to(fsroot)
        if d.is_dir() and (d / "cpu.stat").is_file():
            return [
                x for x in [d, *d.parents] if x.is_relative_to(mount) and (x / "cpu.stat").is_file()
            ]
    raise RuntimeError("cgroup_cpu_stat_not_visible")


def _cores():
    avail = sorted(os.sched_getaffinity(0))
    if len(avail) < 2:
        raise RuntimeError("fewer_than_two_affine_vcpus")

    def core(cpu):
        d = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        return (
            (d / "physical_package_id").read_text().strip(),
            (d / "core_id").read_text().strip(),
        )

    worker = avail[0]
    sup = next((c for c in avail[1:] if core(c) != core(worker)), None)
    if sup is None:
        raise RuntimeError("no_distinct_visible_supervisor_core")
    return worker, sup


def _pressure(path):
    if not path.is_file():
        return None
    out = {}
    for line in path.read_text().splitlines():
        f = line.split()
        found = next((kv for kv in f[1:] if kv.startswith("total=")), None)
        if found is not None:
            out[f[0]] = int(found[6:])
    return out


class Host:
    def __init__(self):
        self.cpus = _cores()
        self.cgs = _cgdirs()
        # At least one observable quota and pressure accounting point is required for inference.
        if not any((d / "cpu.max").is_file() for d in self.cgs):
            raise RuntimeError("cpu_quota_unobservable")
        limits = [
            (d / "cpu.max").read_text().split() for d in self.cgs if (d / "cpu.max").is_file()
        ]
        if any(len(v) != 2 or (v[0] != "max" and int(v[0]) / int(v[1]) < 2) for v in limits):
            raise RuntimeError("insufficient_visible_cpu_quota")
        self.required_throttle = {0}
        self.required_memory = {0}
        for i, d in enumerate(self.cgs):
            if (d / "cpu.max").is_file() and (d / "cpu.max").read_text().split()[0] != "max":
                self.required_throttle.add(i)
            if (d / "memory.max").is_file() and (d / "memory.max").read_text().strip() != "max":
                self.required_memory.add(i)
        if not self.cgs or not (self.cgs[0] / "cpu.pressure").is_file():
            raise RuntimeError("leaf_cpu_pressure_unobservable")

    def info(self):
        limits = []
        for d in self.cgs:

            def get(k, d=d):
                p = d / k
                return p.read_text().strip() if p.is_file() else None

            limits.append(
                dict(
                    cpu_max=get("cpu.max"),
                    memory_max=get("memory.max"),
                    effective_cpus=get("cpuset.cpus.effective"),
                )
            )
        return dict(
            worker_cpu=self.cpus[0],
            supervisor_cpu=self.cpus[1],
            ticks_per_second=os.sysconf("SC_CLK_TCK"),
            visible_limits=limits,
            guest_exclusivity="unproven",
        )

    def snap(self):
        at = time.monotonic_ns()
        cores = {}
        for row in Path("/proc/stat").read_text().splitlines():
            f = row.split()
            if f and re.fullmatch(r"cpu[0-9]+", f[0]) and int(f[0][3:]) in self.cpus:
                a = list(map(int, f[1:9]))
                if len(a) != 8:
                    raise RuntimeError("cpu_counter_columns")
                cores[int(f[0][3:])] = a
        if len(cores) != 2:
            raise RuntimeError("missing_cpu_counters")
        return dict(
            t=at,
            cores=cores,
            load1=os.getloadavg()[0],
            cg=[
                dict(
                    cpu=_fields(d / "cpu.stat"),
                    pressure=_pressure(d / "cpu.pressure"),
                    mem=_fields(d / "memory.events") if (d / "memory.events").is_file() else None,
                )
                for d in self.cgs
            ],
            psi=_pressure(Path("/proc/pressure/cpu")),
        )

    def delta(self, old, new, *, idle=False):
        us = (new["t"] - old["t"]) / 1000
        if us <= 0:
            raise RuntimeError("monotonic_clock_invalid")
        out = dict(elapsed_us=round(us), load1=new["load1"], cpus={}, cgroup=[])
        reasons = []
        for cpu in self.cpus:
            d = [b - a for a, b in zip(old["cores"][cpu], new["cores"][cpu], strict=True)]
            n = sum(d)
            if min(d) < 0 or n <= 0:
                reasons.append("invalid_cpu_counter")
                continue
            steal = d[7] / n
            busy = (n - d[3] - d[4] - d[7]) / n
            out["cpus"][cpu] = dict(total_ticks=n, steal_ticks=d[7], steal=steal, busy=busy)
            if steal > 0.02:
                reasons.append("visible_steal_above_2pct")
            if idle and busy > 0.10:
                reasons.append("idle_busy_above_10pct")
        for ix, (a, b) in enumerate(zip(old["cg"], new["cg"], strict=True)):
            ac, bc = a["cpu"], b["cpu"]
            if ix in getattr(self, "required_throttle", {0}) and (
                "throttled_usec" not in ac or "throttled_usec" not in bc
            ):
                reasons.append("required_throttle_counter_missing")
            if ("throttled_usec" in ac) != ("throttled_usec" in bc):
                reasons.append("missing_throttle_observation")
                continue
            delta = bc.get("throttled_usec", 0) - ac.get("throttled_usec", 0)
            pm = {}
            if a["pressure"] is not None and b["pressure"] is not None:
                pm = {
                    k: b["pressure"][k] - a["pressure"][k]
                    for k in a["pressure"].keys() & b["pressure"].keys()
                }
                if any(v < 0 for v in pm.values()):
                    reasons.append("pressure_counter_reset")
            if ix == 0:
                if not {"some", "full"} <= set(pm):
                    reasons.append("leaf_cpu_pressure_unobservable")
                elif pm["some"] / us > 0.10 or pm["full"] / us > 0.02:
                    reasons.append("leaf_cpu_pressure_limit")
            mem = {}
            if a["mem"] is not None and b["mem"] is not None:
                mem = {
                    k: b["mem"][k] - a["mem"][k]
                    for k in ("oom", "oom_kill", "max", "high")
                    if k in a["mem"] and k in b["mem"]
                }
                if any(mem.values()):
                    reasons.append("memory_pressure_or_counter_reset")
            if ix in getattr(self, "required_memory", {0}) and not {
                "oom",
                "oom_kill",
                "max",
                "high",
            } <= set(mem):
                reasons.append("required_memory_counters_missing")
            out["cgroup"].append(
                dict(
                    throttled_us=delta,
                    throttle_counter_visible="throttled_usec" in bc,
                    throttle_fraction=delta / us,
                    pressure_delta_us=pm,
                    memory_events=mem,
                )
            )
            if delta < 0 or delta / us > 0.01:
                reasons.append("throttle_reset_or_above_1pct")
        if old.get("psi") is not None and new.get("psi") is not None:
            out["guest_cpu_pressure_delta_us"] = {
                k: new["psi"][k] - old["psi"][k] for k in old["psi"].keys() & new["psi"].keys()
            }
        # A root cgroup can omit CFS quota counters. Absence is explicit, never assumed zero.
        if not any(c["throttle_counter_visible"] for c in out["cgroup"]):
            reasons.append("throttling_unobservable")
        out["reasons"] = sorted(set(reasons))
        return out


def order(block):
    # Every six consecutive complete triplets include all six fixed permutations.
    return [
        ("A0", "A1", "C"),
        ("C", "A1", "A0"),
        ("A1", "C", "A0"),
        ("A0", "C", "A1"),
        ("C", "A0", "A1"),
        ("A1", "A0", "C"),
    ][block % 6]


def _quantile(sorted_values, q):
    pos = (len(sorted_values) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return sorted_values[lo] + (pos - lo) * (sorted_values[hi] - sorted_values[lo])


def ratio_interval(logs):
    if not logs or not all(math.isfinite(x) for x in logs):
        raise ValueError("nonfinite_or_empty")
    rng = random.Random(SEED)
    n = len(logs)
    sims = sorted(
        statistics.median([logs[rng.randrange(n)] for j in range(n)]) for i in range(REPS)
    )
    return tuple(
        math.exp(x)
        for x in (statistics.median(logs), _quantile(sims, 0.025), _quantile(sims, 0.975))
    )


def assess(arms, threshold=TIME_GUARD, primary=True):
    # Called only on intended completed triples before releasing conclusions; no discarded rows.
    if not arms or not all(
        len(row) == 3 and all(math.isfinite(x) and x > 0 for x in row) for row in arms
    ):
        raise ValueError("bad_triplet")
    neg = ratio_interval([math.log(a1 / a0) for a0, a1, c in arms])
    cmp = ratio_interval([math.log(c) - 0.5 * (math.log(a0) + math.log(a1)) for a0, a1, c in arms])
    med = tuple(statistics.median(col) for col in zip(*arms, strict=True))
    stable = 1 / threshold <= neg[1] and neg[2] <= threshold and len(arms) >= 12
    gate = (
        "descriptive"
        if not primary or len(arms) < 12
        else "hold_noise"
        if not stable
        else "material_hold"
        if cmp[1] > threshold
        else "pass"
        if cmp[2] <= threshold
        else "inconclusive"
    )
    return dict(
        n=len(arms),
        arm_medians=med,
        AA=neg,
        C_over_sqrt_A0A1=cmp,
        negative_control_ok=stable,
        gate=gate,
    )


def sentinel(ordered_pairs):
    if len(ordered_pairs) != 12:
        return False
    if not all(
        len(row) == 2 and all(math.isfinite(x) and x > 0 for x in row) for row in ordered_pairs
    ):
        return False
    _, lo, hi = ratio_interval([math.log(a1 / a0) for a0, a1 in ordered_pairs])
    return 0.95 <= lo and hi <= TIME_GUARD

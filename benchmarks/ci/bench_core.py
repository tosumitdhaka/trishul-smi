"""Compare two staged *trusted* revisions in one offline GitHub-hosted Linux job.

The workflow owns isolation/staging. This controller refuses to time an
unqualified resource profile. It is not a sandbox for adversarial source.
Inputs, artifact equivalence and operation counts belong to the repo adapter.
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import grp
import hashlib
import json
import os
import platform
import re
import resource
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_host import RSS_GUARD, TIME_GUARD, Host, assess, order, sentinel
from protocol import PROTOCOL, REPS, SENTINEL, panels

CASE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
HEX = re.compile("[0-9a-f]{64}")
KPIS = ("native_wall_ns", "native_cpu_ns", "whole_wall_ns", "peak_rss_bytes")
ARMS = ("A0", "A1", "B")
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)
FIELDS = ("phase", "case", "block", "arm", "reps", "rc", "units", *KPIS, "semantic_sha256")


class BenchmarkHoldError(Exception):
    """No valid inference: stop without resampling or clearing a release gate."""


class BenchmarkInputError(Exception):
    """BenchmarkInputError configuration, bad worker result, or semantic regression."""


def require(ok, reason, error=BenchmarkInputError):
    if not ok:
        raise error(reason)


def jd(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False)


def validate(m):
    require(type(m) is dict and m.get("schema") == 1, "manifest_schema")
    prov = m.get("provenance")
    require(type(prov) is dict, "missing_provenance")
    refs = prov.get("refs")
    require(
        type(refs) is dict
        and type(refs.get("repo")) is str
        and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", refs["repo"]),
        "invalid_source_provenance",
    )
    for key in ("baseline", "candidate"):
        entry = refs.get(key)
        require(
            type(entry) is dict
            and type(entry.get("sha")) is str
            and re.fullmatch("[0-9a-f]{40}", entry["sha"]),
            "missing_exact_source_sha",
        )
        tag = entry.get("tag")
        require(
            tag is None or (type(tag) is str and re.fullmatch("[A-Za-z0-9_.-]{1,80}", tag)),
            "invalid_source_tag",
        )
    require(refs["baseline"]["sha"] != refs["candidate"]["sha"], "identical_source_sha")
    hashes = prov.get("artifact_sha256")
    require(
        type(hashes) is dict
        and all(type(hashes.get(a)) is str and HEX.fullmatch(hashes[a]) for a in ("A", "B"))
        and type(prov.get("fixture_sha256")) is str
        and HEX.fullmatch(prov["fixture_sha256"]),
        "input_artifact_hashes_required",
    )
    require(type(prov.get("toolchain")) is dict and prov["toolchain"], "toolchain_receipt_required")
    require(type(m.get("arms")) is dict and set(m["arms"]) == {"A", "B"}, "invalid_arms")
    for arm in m["arms"].values():
        a = arm.get("argv") if type(arm) is dict else None
        require(
            type(a) is list
            and 1 <= len(a) <= 48
            and all(type(x) is str and 0 < len(x) <= 4096 and "\x00" not in x for x in a),
            "invalid_argv",
        )
        require(
            Path(a[0]).is_absolute() and os.access(a[0], os.X_OK) and Path(a[0]).is_file(),
            "absolute_staged_executable_required",
        )
    require(m["arms"]["A"]["argv"] != m["arms"]["B"]["argv"], "identical_arm_commands")
    libs = m.get("library_dirs", [])
    require(
        type(libs) is list
        and len(libs) <= 6
        and all(
            type(x) is str and ":" not in x and Path(x).is_absolute() and Path(x).is_dir()
            for x in libs
        ),
        "invalid_library_dirs",
    )
    panels = m.get("panels")
    require(type(panels) is list and 4 <= len(panels) <= 12, "invalid_panels")
    seen = set()
    primary = descriptive = smoke = 0
    for item in panels:
        require(type(item) is dict, "invalid_panel")
        case, kind = item.get("case"), item.get("kind")
        require(
            type(case) is str and CASE.fullmatch(case) and case not in seen,
            "invalid_duplicate_case",
        )
        seen.add(case)
        require(
            kind in ("primary", "descriptive") and type(item.get("smoke")) is bool,
            "invalid_panel_kind",
        )
        default = 12 if kind == "primary" else 6
        reps = item.setdefault("reps", 1)
        require(type(reps) is int and 1 <= reps <= 512, "invalid_fixed_panel_reps")
        n = item.setdefault("blocks", default)
        require(
            type(n) is int and n in ((12, 24) if kind == "primary" else (6,)), "invalid_block_count"
        )
        if kind == "primary":
            primary += n
        else:
            descriptive += n
        smoke += item["smoke"]
    require((primary, descriptive) == (96, 12) and 1 <= smoke <= 2, "invalid_panel_schedule")
    require(
        type(m.get("sentinel")) is str and CASE.fullmatch(m["sentinel"]), "invalid_sentinel_case"
    )
    return m


def validate_cohort(m, profile):
    require(
        profile in ("full", "smoke")
        and m.get("protocol") == PROTOCOL
        and m.get("cohort") == profile,
        "wrong_cohort_protocol",
    )
    require(
        m.get("sentinel") == SENTINEL
        and type(m.get("sentinel_reps")) is int
        and m["sentinel_reps"] == REPS,
        "wrong_active_control",
    )
    require(m["panels"] == panels(), "changed_frozen_panel_schedule")
    w = m.get("sentinel_witness")
    require(
        type(w) is dict
        and set(w) == {"case", "semantic_sha256", "units"}
        and w["case"] == SENTINEL
        and type(w["units"]) is int
        and w["units"] == 16
        and type(w["semantic_sha256"]) is str
        and HEX.fullmatch(w["semantic_sha256"]),
        "invalid_installed_real16_compile_witness",
    )
    if profile == "full":
        return [dict(p) for p in m["panels"]]
    return [{**p, "kind": "descriptive", "blocks": 6} for p in m["panels"] if p["smoke"]]


def enforce_limits(info, cpus):
    """Affinity is mutable; the effective kernel cpuset must enforce the same two slots."""
    leaf = info["visible_limits"][0]
    slots = set()
    for part in (leaf.get("effective_cpus") or "").split(","):
        limits = part.split("-")
        require(
            1 <= len(limits) <= 2 and all(x.isdigit() for x in limits),
            "leaf_cpuset_unobservable",
            BenchmarkHoldError,
        )
        low, high = int(limits[0]), int(limits[-1])
        require(
            low <= high <= 65535 and high - low <= 1,
            "leaf_cpuset_not_two_slots",
            BenchmarkHoldError,
        )
        slots.update(range(low, high + 1))
    require(
        slots == set(cpus) and len(slots) == 2, "leaf_cpuset_not_selected_two", BenchmarkHoldError
    )
    budgets = [
        int(x["memory_max"])
        for x in info["visible_limits"]
        if x.get("memory_max") not in (None, "max")
    ]
    require(
        leaf.get("memory_max") == str(8 << 30) and min(budgets, default=0) == 8 << 30,
        "8GiB_leaf_and_effective_memory_required",
        BenchmarkHoldError,
    )
    return min(budgets)


def quiet_leaf(leaf):
    # An adapter can leave a helper in a new session. Never kill an arbitrary
    # PID: terminate the dedicated KillMode=control-group service on HOLD.
    require(
        "nr_descendants 0" in (leaf / "cgroup.stat").read_text().splitlines(),
        "nested_service_cgroups",
        BenchmarkHoldError,
    )
    for attempt in range(5):
        if (leaf / "cgroup.procs").read_text().split() == [str(os.getpid())]:
            return
        if attempt < 4:
            time.sleep(0.02)
    raise BenchmarkHoldError("unexpected_task_in_measurement_service")


def host_profile(host):
    """Enforce observable restrictions; never infer quiet hardware from a label."""
    require(
        platform.system() == "Linux" and platform.machine() == "x86_64",
        "linux_x64_required",
        BenchmarkHoldError,
    )
    require(os.geteuid() != 0, "root_measurement_refused", BenchmarkHoldError)
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    require(
        status.get("NoNewPrivs", "").strip() == "1"
        and int(status["CapEff"], 16) == 0
        and int(status["CapAmb"], 16) == 0,
        "unprivileged_service_required",
        BenchmarkHoldError,
    )
    gids = {os.getgid(), os.getegid(), *os.getgroups()}
    require(
        not gids.intersection(
            {g.gr_gid for g in grp.getgrall() if g.gr_name in {"root", "docker", "lxd", "sudo"}}
        ),
        "privileged_service_group",
        BenchmarkHoldError,
    )
    require(
        not any(
            os.access(p, os.W_OK)
            for p in ("/run/docker.sock", "/var/run/docker.sock", "/run/containerd/containerd.sock")
        ),
        "writable_host_socket",
        BenchmarkHoldError,
    )
    require(
        {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"},
        "network_namespace_not_offline",
        BenchmarkHoldError,
    )
    require(
        len(os.sched_getaffinity(0)) == 2 and set(host.cpus) == os.sched_getaffinity(0),
        "two_distinct_cpu_slots_required",
        BenchmarkHoldError,
    )
    info = host.info()
    budget = enforce_limits(info, host.cpus)
    quiet_leaf(host.cgs[0])
    require(
        (host.cgs[0] / "memory.events").is_file(),
        "leaf_memory_events_unobservable",
        BenchmarkHoldError,
    )
    cpu = next(
        (
            s.split(":", 1)[1].strip()
            for s in Path("/proc/cpuinfo").read_text().splitlines()
            if s.startswith("model name")
        ),
        None,
    )
    require(cpu is not None, "cpu_model_unobservable", BenchmarkHoldError)
    info.update(
        kernel=platform.release(),
        cpu_model=cpu,
        architecture=platform.machine(),
        netns=os.readlink("/proc/self/ns/net"),
        memory_budget_bytes=budget,
    )
    return info


def worker_receipt(value, reps):
    require(
        type(value) is dict
        and type(value.get("semantic_sha256")) is str
        and HEX.fullmatch(value["semantic_sha256"]),
        "invalid_semantic_digest",
    )
    for k in ("units", "reps", "native_wall_ns", "native_cpu_ns", "peak_rss_bytes"):
        require(type(value.get(k)) is int and 0 < value[k] <= 2**63 - 1, "invalid_metric_" + k)
    require(value["reps"] == reps and value["units"] % reps == 0, "repetition_or_unit_mismatch")
    return {
        k: value[k]
        for k in (
            "units",
            "reps",
            "semantic_sha256",
            "native_wall_ns",
            "native_cpu_ns",
            "peak_rss_bytes",
        )
    }


class Report:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(mode=0o700)
        self.count = 0
        self.hash = hashlib.sha256()
        self.panels = {}
        self.summary = {"schema": 1, "protocol": PROTOCOL, "panels": self.panels}
        with (self.dir / "rows.csv").open("x", newline="") as f:
            csv.writer(f).writerow(FIELDS)

    def event(self, kind, **fields):
        line = (jd({"kind": kind, "index": self.count, **fields}) + "\n").encode()
        require(len(line) < 131_072 and self.count < 4000, "evidence_bound", BenchmarkHoldError)
        with (self.dir / "events.jsonl").open("ab") as f:
            f.write(line)
        self.hash.update(line)
        self.count += 1

    def row(self, info):
        with (self.dir / "rows.csv").open("a", newline="") as f:
            csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore").writerow(info)

    def finish(self, status, reason):
        self.event("terminal", status=status, reason=reason)
        self.summary.update(
            status=status, reason=reason, events=self.count, events_sha256=self.hash.hexdigest()
        )
        (self.dir / "summary.json").write_text(jd(self.summary) + "\n")
        lines = [
            "# Same-job Linux benchmark",
            "",
            f"**{status}**: {reason}.",
            "",
            "Absolute medians and paired intervals are relative only to this VM and this job.",
            "Smoke and six-block cells are descriptive; missing or noisy panels certify nothing.",
            "",
            "| Case | Metric | Baseline A0 | Baseline A1 | Candidate "
            "| Paired candidate ratio [95% interval] | Gate |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
        prov = self.summary.get("provenance", {})
        if prov:
            refs = prov["refs"]

            def label(key):
                r = refs[key]
                return f"{r.get('tag') or 'commit'} ({r['sha']})"

            lines[4:4] = [
                f"Repo: {refs['repo']}. Baseline: {label('baseline')}.",
                f"Candidate: {label('candidate')}. Profile: {self.summary['profile']}.",
                "",
            ]
        for case, panel in self.panels.items():
            for metric, r in panel["metrics"].items():
                a0, a1, b = r["arm_medians"]
                ratio, lo, hi = r["C_over_sqrt_A0A1"]
                lines.append(
                    f"| {case} | {metric} | {a0:.1f} | {a1:.1f} | {b:.1f} "
                    f"| {ratio:.4f} [{lo:.4f}, {hi:.4f}] | {r['gate']} |"
                )
        if self.panels:
            lines.extend(
                [
                    "",
                    "| Case | Units per sample | Baseline A0 units/s | A1 units/s | "
                    "Candidate units/s |",
                    "|---|---:|---:|---:|---:|",
                ]
            )
            for case, panel in self.panels.items():
                rates = panel["median_units_per_second"]
                lines.append(
                    f"| {case} | {panel['units_per_sample']} | {rates['A0']:.2f} "
                    f"| {rates['A1']:.2f} | {rates['B']:.2f} |"
                )
        lines.extend(["", f"Raw events: {self.count}; SHA-256 `{self.hash.hexdigest()}`."])
        (self.dir / "summary.md").write_text("\n".join(lines) + "\n")


def interrupt(signum, frame):
    raise BenchmarkHoldError("timeout" if signum == signal.SIGALRM else "interrupted")


def run_child(argv, env, wd, cpu, deadline):
    """Blocking wait with an owned, unreaped session leader during cleanup.

    The containing transient service's KillMode=control-group and RuntimeMaxSec
    bound exceptional shutdown beyond ordinary process-group cleanup.
    """
    remaining = min(180.0, deadline - time.monotonic())
    require(remaining > 0, "phase_deadline", BenchmarkHoldError)
    # Bound only stdout, not the adapter's normal compiled output files. The
    # inherited open-file description records the number of bytes written.
    # A sealed memfd cannot grow even if a broken worker prints indefinitely.
    proc = None
    fd = os.memfd_create("bench-json", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    with os.fdopen(fd, "w+b", buffering=0) as output:
        os.ftruncate(fd, 65537)
        # Linux x86_64 UAPI values from linux/fcntl.h for CPython builds
        # that do not export these optional fcntl constants.
        fcntl.fcntl(
            fd,
            getattr(fcntl, "F_ADD_SEALS", 1033),
            getattr(fcntl, "F_SEAL_GROW", 4)
            | getattr(fcntl, "F_SEAL_SHRINK", 2)
            | getattr(fcntl, "F_SEAL_SEAL", 1),
        )
        oldmask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        try:

            def setup():
                os.sched_setaffinity(0, {cpu})
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
                signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)

            start = time.perf_counter_ns()
            proc = subprocess.Popen(
                argv,
                cwd=wd,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
                preexec_fn=setup,
            )
            signal.setitimer(signal.ITIMER_REAL, remaining)
            signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)
            # Leave pid reserved during group kill even after normal main exit.
            os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
            elapsed = time.perf_counter_ns() - start
        finally:
            signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
            try:
                signal.setitimer(signal.ITIMER_REAL, 0)
                if proc is not None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    _, st, ru = os.wait4(proc.pid, 0)
                    proc.returncode = os.waitstatus_to_exitcode(st)
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)
        size = os.lseek(fd, 0, os.SEEK_CUR)
        require(size <= 65536, "worker_output_cap")
        raw = os.pread(fd, size, 0)
    return proc.returncode, elapsed, raw, ru.ru_utime, ru.ru_stime


class Controller:
    def __init__(self, m, profile, report):
        self.m, self.profile, self.report = m, profile, report
        self.deadline = time.monotonic() + (3900 if profile == "full" else 750)
        try:
            self.host = Host()
            info = host_profile(self.host)
        except (OSError, RuntimeError, KeyError, ValueError) as e:
            reason = "resource_observer_unavailable"
            if isinstance(e, FileNotFoundError) and "/topology/" in str(e.filename):
                reason = "cpu_topology_unavailable"
            elif isinstance(e, RuntimeError) and re.fullmatch("[a-z0-9_]{1,80}", str(e)):
                reason = str(e)
            raise BenchmarkHoldError(reason) from e
        self.report.summary["host"] = info
        self.report.event("host", **info)
        os.sched_setaffinity(0, {self.host.cpus[1]})
        self.expected = {}

    def one(self, arm, case, reps, phase, block):
        require(time.monotonic() < self.deadline, "phase_deadline", BenchmarkHoldError)
        job = {"arm": arm, "case": case, "phase": phase, "block": block, "reps": reps}
        argv = self.m["arms"]["B" if arm == "B" else "A"]["argv"] + [
            "--case",
            case,
            "--reps",
            str(reps),
        ]
        with tempfile.TemporaryDirectory(prefix="trishul-worker-") as wd:
            home = Path(wd) / "home"
            home.mkdir(mode=0o700)
            tmp = Path(wd) / "tmp"
            tmp.mkdir(mode=0o700)
            env = dict(
                HOME=str(home),
                TMPDIR=str(tmp),
                PATH="/usr/bin:/bin",
                LANG="C.UTF-8",
                LC_ALL="C.UTF-8",
                TZ="UTC",
                PYTHONHASHSEED="42",
                PYTHONDONTWRITEBYTECODE="1",
                PYTHONNOUSERSITE="1",
                OMP_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
                RAYON_NUM_THREADS="1",
                CARGO_NET_OFFLINE="true",
                NO_COLOR="1",
            )
            if self.m.get("library_dirs"):
                env["LD_LIBRARY_PATH"] = ":".join(self.m["library_dirs"])
            quiet_leaf(self.host.cgs[0])
            self.report.event("child_start", **job)
            old = self.host.snap()
            started = time.perf_counter_ns()
            try:
                rc, wall, raw, ut, st = run_child(argv, env, wd, self.host.cpus[0], self.deadline)
            except (
                BenchmarkHoldError,
                BenchmarkInputError,
                OSError,
                subprocess.SubprocessError,
            ) as exc:
                elapsed = time.perf_counter_ns() - started
                try:
                    delta = self.host.delta(old, self.host.snap())
                except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                    delta = {"reasons": ["host_delta_unavailable"]}
                reason = (
                    str(exc)
                    if isinstance(exc, (BenchmarkHoldError, BenchmarkInputError))
                    else type(exc).__name__
                )
                self.report.event(
                    "child_abort", **job, reason=reason, elapsed_ns=elapsed, host=delta
                )
                self.report.row(job)
                raise BenchmarkHoldError("worker_aborted_" + reason) from exc
            delta = self.host.delta(old, self.host.snap())
            self.report.event(
                "child_exit",
                **job,
                rc=rc,
                whole_wall_ns=wall,
                cpu_user_s=ut,
                cpu_sys_s=st,
                stdout_sha256=hashlib.sha256(raw).hexdigest(),
                host=delta,
            )
            partial = {**job, "rc": rc, "whole_wall_ns": wall}
            try:
                quiet_leaf(self.host.cgs[0])
            except BenchmarkHoldError:
                self.report.row(partial)
                raise
            if rc:
                self.report.row(partial)
                require(not delta["reasons"], "host_invalid_on_worker_exit", BenchmarkHoldError)
                # 42 is reserved for an adapter-confirmed semantic mismatch
                # against a known expected fixture; arbitrary nonzero exit is
                # insufficient evidence to blame a product for an infra error.
                if rc == 42 and arm == "B" and phase == "correctness" and case in self.expected:
                    raise BenchmarkInputError("candidate_correctness_failure_" + case)
                raise BenchmarkHoldError("worker_nonzero_" + arm + "_" + str(rc))
            try:
                result = worker_receipt(json.loads(raw), reps)
                require(
                    result["native_wall_ns"] <= wall
                    and result["peak_rss_bytes"] <= 8 * 1024**3
                    and result["native_cpu_ns"] <= int((ut + st) * 1e9) + 1_000_000,
                    "worker_metric_outside_observed_limits",
                )
            except (BenchmarkInputError, ValueError, UnicodeError) as exc:
                self.report.row(partial)
                raise BenchmarkHoldError("invalid_worker_receipt_or_host") from exc
            data = {**job, **result, "whole_wall_ns": wall, "rc": rc}
            self.report.row(data)
            self.report.event("sample", **data)
        if phase != "correctness":
            require(not delta["reasons"], "active_host_hold", BenchmarkHoldError)
        digest = (result["semantic_sha256"], result["units"] // reps)
        if case not in self.expected:
            self.expected[case] = digest
        require(
            digest == self.expected[case], "same_work_or_semantic_delta_" + case, BenchmarkHoldError
        )
        require(time.monotonic() <= self.deadline, "phase_deadline", BenchmarkHoldError)
        return data

    def execute(self):
        items = validate_cohort(self.m, self.profile)
        checks = [(self.m["sentinel"], 1)] + [(p["case"], p["reps"]) for p in items]
        for case, reps in dict.fromkeys(checks):
            for arm in ARMS:
                self.one(arm, case, reps, "correctness", -1)
        w = self.m["sentinel_witness"]
        require(
            self.expected.get(SENTINEL) == (w["semantic_sha256"], w["units"]),
            "active_control_disagrees_with_installed_compile_witness",
            BenchmarkHoldError,
        )
        self.report.event("parity_preflight_passed", cases=len(self.expected))
        for i in range(5):
            s = self.host.snap()
            time.sleep(1)
            d = self.host.delta(s, self.host.snap(), idle=True)
            self.report.event("idle", i=i, host=d)
            require(not d["reasons"], "idle_host_hold", BenchmarkHoldError)
        end = self.deadline
        self.deadline = min(end, time.monotonic() + 480)
        pairs = []
        for i in range(12):
            pair = {}
            for arm in ("A0", "A1") if i % 2 == 0 else ("A1", "A0"):
                x = self.one(arm, SENTINEL, REPS, "sentinel", i)
                require(
                    x["native_wall_ns"] >= 250_000_000,
                    "active_sentinel_under_250ms",
                    BenchmarkHoldError,
                )
                pair[arm] = x
            pairs.append(pair)
        for key in ("native_wall_ns", "native_cpu_ns", "whole_wall_ns"):
            require(
                sentinel([(p["A0"][key], p["A1"][key]) for p in pairs]),
                "active_AA_hold_" + key,
                BenchmarkHoldError,
            )
        self.report.event(
            "active_AA_passed",
            case=SENTINEL,
            pairs=len(pairs),
            calls_per_child=REPS,
            targets_per_child=16,
        )
        self.deadline = end
        held = False
        for p in items:
            case = p["case"]
            primary = p["kind"] == "primary"
            n = p["blocks"]
            rows = []
            for i in range(n):
                start = self.host.snap()
                by = {}
                for oldarm in order(i):
                    arm = "B" if oldarm == "C" else oldarm
                    by[arm] = self.one(arm, case, p["reps"], "measure", i)
                if any(x["whole_wall_ns"] < 250_000_000 for x in by.values()):
                    d = self.host.delta(start, self.host.snap())
                    duty = sum(x["whole_wall_ns"] for x in by.values()) / (1000 * d["elapsed_us"])
                    self.report.event("short_block", case=case, block=i, duty=duty, host=d)
                    require(
                        d["elapsed_us"] >= 250000 and duty >= 0.5 and not d["reasons"],
                        "short_block_host_indeterminate",
                        BenchmarkHoldError,
                    )
                rows.append(by)
            metrics = {
                k: assess(
                    [tuple(r[a][k] for a in ARMS) for r in rows],
                    RSS_GUARD if k == "peak_rss_bytes" else TIME_GUARD,
                    primary=primary,
                )
                for k in KPIS
            }
            rates = {
                a: statistics.median(r[a]["units"] * 1e9 / r[a]["native_wall_ns"] for r in rows)
                for a in ARMS
            }
            panel = dict(
                n=n,
                reps_per_fresh_worker=p["reps"],
                primary=primary,
                units_per_sample=rows[0]["A0"]["units"],
                median_units_per_second=rates,
                metrics=metrics,
            )
            self.report.panels[case] = panel
            self.report.event("panel", case=case, **panel)
            held |= primary and any(x["gate"] != "pass" for x in metrics.values())
            require(time.monotonic() <= self.deadline, "phase_deadline", BenchmarkHoldError)
        if held:
            raise BenchmarkHoldError("one_or_more_performance_gates_held")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--profile", choices=["smoke", "full"], required=True)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args(argv)
    report = Report(a.out)
    oldhandlers = {s: signal.signal(s, interrupt) for s in SIGNALS}
    try:
        with a.manifest.open("rb") as f:
            raw = f.read(65537)
        require(len(raw) <= 65536, "manifest_too_large")
        m = validate(json.loads(raw))
        schedule = validate_cohort(m, a.profile)
        comparison = m["provenance"].get("comparison_kind")
        require(
            comparison in ("distinct_runtime_inputs", "manual_same_runtime_control"),
            "invalid_comparison_kind",
        )
        report.summary.update(
            comparison_kind=comparison,
            profile=a.profile,
            manifest_sha256=hashlib.sha256(raw).hexdigest(),
            provenance=m["provenance"],
        )
        report.event(
            "start",
            profile=a.profile,
            schedule=schedule,
            comparison_kind=comparison,
            sentinel=m["sentinel"],
            calls_per_child=REPS,
            sentinel_witness=m["sentinel_witness"],
            manifest_sha256=report.summary["manifest_sha256"],
        )
        Controller(m, a.profile, report).execute()
        if comparison == "manual_same_runtime_control":
            status, reason, code = "CONTROL", "manual_same_runtime_not_a_product_comparison", 0
        elif a.profile == "full":
            status, reason, code = "PASS", "all_primary_gates_passed", 0
        else:
            status, reason, code = "DESCRIPTIVE", "smoke_not_a_release_gate", 0
    except BenchmarkHoldError as e:
        status, reason, code = "HOLD", str(e), 3
    except BenchmarkInputError as e:
        status, reason, code = "FAIL", str(e), 2
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as e:
        status, reason, code = "HOLD", "observer_or_input_error_" + type(e).__name__, 3
    finally:
        for s, h in oldhandlers.items():
            signal.signal(s, h)
    report.finish(status, reason)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

"""One baseline-only scheduler-pressure diagnostic. Not a performance gate."""
import argparse
from collections import Counter
import csv
import fcntl
import hashlib
import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench_core import (
    SIGNALS, BenchmarkHoldError, host_profile, interrupt, quiet_leaf,
    require, run_child, worker_receipt,
)
from bench_host import Host
from psi_synthetic import expected

PLAN_FILE = HERE / "psi_plan.json"
PLAN = json.loads(PLAN_FILE.read_bytes())
P = PLAN
B = P["baseline"]
FIELDS = ("case", "block", "position", "status", "leaf_some", "leaf_full",
          "native_wall_ns", "whole_wall_ns", "sample_count", "miss_count",
          "live_tasks_max", "runnable_overlap_snapshots", "worker_wait_ns",
          "worker_wait_fraction", "owned_task_identities", "affinity_transition_tasks", "stable_worker_identities", "both_slots_snapshots", "wait4_cpu_fraction", "observer_cpu_fraction", "host_reasons")


def hold(ok, reason):
    require(ok, reason, BenchmarkHoldError)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def order(block):
    return [P["cases"][(i + block) % len(P["cases"])] for i in P["index_order"]]


def task_stat(path):
    # /proc stat field 2 can contain parentheses/spaces. Do not record comm.
    s = path.read_text()
    fields = s[s.rindex(")") + 2:].split()
    return (int(fields[2]), int(fields[3]), int(fields[19]), fields[0], int(fields[36]))


def observe_self(observer):
    # The observer runs on the second isolated slot, shared with one synthetic
    # worker in the spread control. Its own runtime/run-delay is never counted
    # as work done by the owned child session.
    p = Path("/proc/self/task") / str(os.getpid())
    a = task_stat(p / "stat")
    vals = tuple(map(int, (p / "schedstat").read_text().split()))
    c = task_stat(p / "stat")
    hold(a[:3] == c[:3] and os.sched_getaffinity(0) == {observer}
         and len(vals) == 3 and min(vals) >= 0, "observer_schedstat_unavailable")
    return a[2], vals


def observer_delta(old, new):
    hold(old[0] == new[0], "observer_task_identity_changed")
    delta = [b-a for a,b in zip(old[1],new[1],strict=True)]
    hold(min(delta) >= 0, "observer_schedstat_counter_reset")
    return dict(runtime_ns=delta[0], wait_ns=delta[1], slices=delta[2])

def sample_tasks(leaf, leader, worker, observer, case):
    """Only this service's owned session; identities checked across proc reads."""
    pids = [int(v) for v in (leaf / "cgroup.procs").read_text().split()]
    hold(len(pids) <= P["max_live_tasks"] + 1, "too_many_service_processes")
    hold(os.getpid() in pids, "observer_missing_from_service")
    rows, misses = [], 0
    for pid in sorted(pids):
        if pid == os.getpid():
            continue
        root = Path("/proc") / str(pid)
        try:
            proc = task_stat(root / "stat")
            hold(proc[:2] == (leader, leader), "foreign_measurement_session")
            tids = list((root / "task").iterdir())
            hold(len(tids) + len(rows) <= P["max_live_tasks"], "too_many_live_tasks")
        except (FileNotFoundError, ProcessLookupError):
            misses += 1
            continue
        for task in sorted(tids):
            tid = int(task.name)
            try:
                a = task_stat(task / "stat")
                held = sorted(os.sched_getaffinity(tid))
                stat = tuple(map(int, (task / "schedstat").read_text().split()))
                c = task_stat(task / "stat")
                proc_after = task_stat(root / "stat")
            except (FileNotFoundError, ProcessLookupError):
                misses += 1
                continue
            hold(a[:3] == c[:3] and proc[:3] == proc_after[:3], "task_identity_changed")
            hold(a[:2] == (leader, leader), "foreign_task_session")
            hold(held == [worker] or (case == "spread" and held == [observer]), "unexpected_task_affinity")
            hold(len(stat) == 3 and min(stat) >= 0, "schedstat_unavailable")
            # last observed CPU and state are snapshots, not synchronous across tasks.
            rows.append([pid, proc[2], tid, a[2], c[3], c[4], held[0], *stat])
    return rows, misses


class TaskEvidence:
    def __init__(self, worker, case):
        self.worker = worker
        self.case = case
        self.tasks = {}
        self.first = {}
        self.seen = Counter()
        self.transition = set()
        self.max_live = self.overlap = self.misses = self.count = self.both_slots = 0

    def observe(self, rows, misses):
        self.misses += misses
        self.count += 1
        self.max_live = max(self.max_live, len(rows))
        if sum(r[4] == "R" and r[6] == self.worker for r in rows) >= 2:
            self.overlap += 1
        # Spread witnesses actual concurrently sampled runnable work on both
        # assigned slots. Sequential snapshots are approximate, not a trace.
        aff = {r[6] for r in rows if r[4] == "R"}
        if self.worker in aff and len(aff) == 2:
            self.both_slots += 1
        for r in rows:
            key = tuple(r[:4])
            prev = self.tasks.get(key)
            cur = (r[6], *r[7:])
            if prev is None:
                self.first[key] = cur
            self.seen[key] += 1
            if prev is not None:
                hold(all(a >= b for a, b in zip(cur[1:], prev[1:], strict=True)),
                     "schedstat_counter_reset")
                if cur[0] != prev[0]:
                    hold(self.case == "spread" and prev[0] == self.worker and key not in self.transition,
                         "unexpected_affinity_transition")
                    self.transition.add(key)
            self.tasks[key] = cur
        hold(len(self.tasks) <= P["max_distinct_task_identities"], "task_identity_cap")

    def summarize(self, whole):
        # Sum last-minus-first waits for multiply observed, stable-affinity
        # worker tasks. Exclude pre-first-observation/preexec wait, first-only
        # short-lived identities, transitions and all observer-slot tasks.
        keys = [k for k,v in self.tasks.items() if v[0]==self.worker
                and k not in self.transition and self.seen[k] >= 2]
        wait = sum(self.tasks[k][2]-self.first[k][2] for k in keys)
        return dict(sample_count=self.count, miss_count=self.misses,
                    live_tasks_max=self.max_live, runnable_overlap_snapshots=self.overlap,
                    worker_wait_ns=wait, worker_wait_fraction=wait / whole,
                    owned_task_identities=len(self.tasks), affinity_transition_tasks=len(self.transition),
                    stable_worker_identities=len(keys), both_slots_snapshots=self.both_slots)



class Report:
    def __init__(self, root):
        self.root = root
        self.dir = root / "measure" / "receipts"
        self.dir.mkdir(mode=0o700)
        self.events = self.dir / "events.jsonl"
        self.rows = []
        self.hash = hashlib.sha256()
        self.count = self.size = 0
        self.summary = {"schema": 1, "protocol": P["protocol"],
                        "plan": P, "plan_sha256": sha(PLAN_FILE.read_bytes()),
                        "diagnostic_only": True}

    def event(self, kind, **fields):
        line = (json.dumps(dict(kind=kind, index=self.count, **fields),
                           sort_keys=True, allow_nan=False) + "\n").encode()
        # Reserve space for an abort/terminal receipt.
        reserve = 0 if kind == "terminal" else 4096 if kind == "child_abort" else 65536
        hold(len(line) < 65536 and self.size + len(line) < P["max_evidence_bytes"] - reserve,
             "diagnostic_evidence_cap")
        with self.events.open("ab") as f:
            f.write(line)
        self.size += len(line)
        self.count += 1
        self.hash.update(line)

    def row(self, row):
        self.rows.append(row)
        pending=self.dir / "rows.csv.part"
        with pending.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(self.rows)
        pending.replace(self.dir / "rows.csv")

    def finish(self, status, reason):
        try:
            self.event("terminal", status=status, reason=reason)
        except BenchmarkHoldError:
            status, reason = "HOLD", "diagnostic_evidence_cap"
        self.summary.update(status=status, reason=reason, complete_rows=len(self.rows),
                            events=self.count, events_sha256=self.hash.hexdigest(),
                            rows=self.rows, valid_performance_triplets=0)
        (self.dir / "summary.json").write_text(json.dumps(self.summary, sort_keys=True) + "\n")
        (self.dir / "summary.md").write_text(
            "# Baseline-only PSI diagnostic\n\n"
            f"**{status}**: {reason}.\n\n"
            f"Completed diagnostic controls: {len(self.rows)}/25.\n"
            "No candidate arm, A/A benchmark, performance qualification or release clearance.\n"
            "See raw evidence; never interpret these observations as relative performance.\n"
        )
        return status


def sampled_child(argv, env, wd, host, deadline, report, case, block):
    """Same reserved-session-leader cleanup as benchmark, plus bounded polling."""
    rem = min(P["max_child_seconds"], deadline - time.monotonic())
    hold(rem > 0, "diagnostic_deadline")
    proc = None
    fd = os.memfd_create("psi-worker-json", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    evidence = TaskEvidence(host.cpus[0], case)
    with os.fdopen(fd, "w+b", buffering=0) as output:
        os.ftruncate(fd, 65537)
        fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", 1033),
                    getattr(fcntl, "F_SEAL_GROW", 4) |
                    getattr(fcntl, "F_SEAL_SHRINK", 2) |
                    getattr(fcntl, "F_SEAL_SEAL", 1))
        oldmask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        try:
            def setup():
                os.sched_setaffinity(0, {host.cpus[0]})
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
                signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)
            started = time.monotonic_ns()
            proc = subprocess.Popen(argv, cwd=wd, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.DEVNULL, env=env, start_new_session=True,
                                    preexec_fn=setup)
            signal.setitimer(signal.ITIMER_REAL, rem)
            signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)
            step = P["observation_period_ms"] * 1_000_000
            for i in range(P["max_samples_per_child"]):
                due = started + i * step
                left = (due - time.monotonic_ns()) / 1e9
                if left > 0:
                    time.sleep(left)
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    break
                timestamp = time.monotonic_ns()
                hold(timestamp - due < P["max_snapshot_late_ms"] * 1_000_000,
                     "observer_sampling_deadline_missed")
                rows, misses = sample_tasks(host.cgs[0], proc.pid, *host.cpus, case)
                evidence.observe(rows, misses)
                report.event("task_snapshot", case=case, block=block, sample=i,
                             offset_ns=timestamp - started, late_ns=max(0, timestamp-due),
                             observation_ns=time.monotonic_ns()-timestamp,
                             tasks=rows, transient_read_misses=misses)
            else:
                raise BenchmarkHoldError("child_sample_limit")
            elapsed = time.monotonic_ns() - started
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
        hold(0 < size <= 65536, "worker_output_cap")
        raw = os.pread(fd, size, 0)
    hold(evidence.count > 0 and evidence.tasks, "no_owned_task_observation")
    return proc.returncode, elapsed, raw, ru, evidence.summarize(elapsed)


def env_for(wd):
    tmp, home = Path(wd) / "tmp", Path(wd) / "home"
    tmp.mkdir()
    home.mkdir()
    lib = Path(sys.base_prefix).resolve() / sys.platlibdir
    hold(lib.is_dir(), "runtime_library_missing")
    return dict(HOME=str(home), TMPDIR=str(tmp), PATH="/usr/bin:/bin",
                LANG="C.UTF-8", LC_ALL="C.UTF-8", TZ="UTC", PYTHONHASHSEED="42",
                PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
                OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
                RAYON_NUM_THREADS="1", LD_LIBRARY_PATH=str(lib))


def product_argv(root, case, check_only=False):
    rec = P["case_receipts"][case]
    result = [str(root/"build-A/runtime/bin/python"), "-I", "-B",
              str(HERE/"python_worker.py"), "--input", str(root/"input"),
              "--prime-root", str(root/"build-A/primes"), "--case", rec["case"],
              "--reps", str(1 if check_only else rec["reps"])]
    if check_only:
        result.append("--check-only")
    return result


def baseline_proof(root, host, deadline, report):
    prov = json.loads((root/"input/provenance.json").read_bytes())
    build = json.loads((root/"build-A/build.json").read_bytes())
    r = prov["refs"]["baseline"]
    hold("candidate" not in prov["refs"] and set(prov["trees"]) == {"A"}
         and not (root/"build-B").exists(), "nonbaseline_input")
    hold(r["tag"] == B["tag"] and r["sha"] == B["sha"]
         and r["release_id"] == B["release_id"] and r["published_at"]
         and build["source_sha"] == B["sha"] and build["version"] == "0.6.2"
         and build["wheel_sha256"] == B["wheel_sha256"]
         and build["sdist_sha256"] == B["sdist_sha256"] and build["runtime_files"] == 45
         and prov["trees"]["A"] == B["tree"]
         and build["common_dependency_lock"] == prov["inputs_lock_sha256"],
         "baseline_provenance_mismatch")
    primes = {p.parent.name: sha(p.read_bytes())
              for p in sorted((root/"build-A/primes").glob("*/prime.json"))}
    hold(set(primes) == {"tiny-strict", "tiny-permissive", "real16-strict", "real16-permissive"},
         "baseline_primes_incomplete")
    proof = dict(provenance=prov, build=build, prime_sha256=primes, cases={})
    report.summary["baseline"] = proof
    proof_path = root/"measure"/"correctness.json"
    def checkpoint():
        pending = proof_path.with_suffix(".part")
        pending.write_text(json.dumps(proof, sort_keys=True)+"\n")
        pending.replace(proof_path)
    checkpoint()
    for case in ("tiny512", "real16_cold"):
        quiet_leaf(host.cgs[0])
        with tempfile.TemporaryDirectory(prefix="psi-proof-") as wd:
            env = env_for(wd)
            old = host.snap()
            rc, _, raw, _, _ = run_child(product_argv(root, case, True), env, wd,
                                         host.cpus[0], min(deadline,time.monotonic()+60))
            delta = host.delta(old, host.snap())
            report.event("baseline_correctness", case=case, rc=rc, host=delta,
                         stdout_sha256=sha(raw))
            quiet_leaf(host.cgs[0])
            hold(rc == 0 and not delta["reasons"], "baseline_correctness_host_or_worker")
            hold(0 < len(raw) < 512, "baseline_correctness_receipt_size")
            row = json.loads(raw)
            exp = P["case_receipts"][case]
            hold(row == dict(case=exp["case"], semantic_sha256=exp["digest"],
                             units=exp["units"]//exp["reps"]), "baseline_correctness_mismatch")
            proof["cases"][case] = row
            checkpoint()
    report.summary["baseline_correctness_sha256"] = sha(proof_path.read_bytes())


def decision(rows):
    if [(r["case"], r["block"], r["position"]) for r in rows] != [
        (c, b, i) for b in range(P["blocks"]) for i, c in enumerate(order(b))
    ]:
        return False
    d = P["decision"]
    if any(r["observer_cpu_fraction"] > d["observer_cpu_fraction_max"] for r in rows):
        return False
    for case in d["clean_cases"]:
        group = [r for r in rows if r["case"] == case]
        if len(group) != d["all_clean_count"] or any(r["status"] != "clean" for r in group):
            return False
        if case == "solo" and any(r["owned_task_identities"] != d["solo_exact_task_identities"] for r in group):
            return False
        if case == "spread" and any(r["both_slots_snapshots"] < d["spread_both_slots_snapshots_min"] for r in group):
            return False
    for case in d["elevated_cases"]:
        group = [r for r in rows if r["case"] == case]
        if len(group) != 5:
            return False
        n = sum(r["status"] == "expected_some_pressure" and
                r["runnable_overlap_snapshots"] >= d["runnable_overlap_snapshots_min"] and
                r["worker_wait_fraction"] >= d["observed_worker_wait_fraction_min"] and
                r["wait4_cpu_fraction"] >= d["wait4_cpu_fraction_min"] and
                r["live_tasks_max"] >= d["sampled_live_tasks_min"] for r in group)
        if n < d["elevated_count"]:
            return False
    return True


def run(root, report):
    deadline = time.monotonic() + P["max_diagnostic_seconds"]
    host = Host()
    report.summary["host"] = host_profile(host)
    report.event("host", **report.summary["host"])
    os.sched_setaffinity(0, {host.cpus[1]})
    # No kernel config changes. Some kernels disable detailed run-delay accounting.
    schedstats = Path("/proc/sys/kernel/sched_schedstats")
    report.event("schedstat_visibility", value=schedstats.read_text().strip()
                 if schedstats.is_file() else "unobservable")
    baseline_proof(root, host, deadline, report)
    for i in range(P["idle_probes"]):
        quiet_leaf(host.cgs[0])
        old = host.snap()
        time.sleep(1)
        delta = host.delta(old, host.snap(), idle=True)
        report.event("idle", i=i, host=delta)
        hold(not delta["reasons"], "idle_host_hold")
    for block in range(P["blocks"]):
        for position, case in enumerate(order(block)):
            hold(time.monotonic() < deadline, "diagnostic_deadline")
            quiet_leaf(host.cgs[0])
            with tempfile.TemporaryDirectory(prefix="psi-diagnostic-") as wd:
                env = env_for(wd)
                if case in P["case_receipts"]:
                    argv = product_argv(root, case)
                else:
                    argv = [sys.executable, "-I", "-B", str(HERE/"psi_synthetic.py"),
                            "--case", case, "--worker", str(host.cpus[0]),
                            "--observer", str(host.cpus[1])]
                report.event("child_start", case=case, block=block, position=position)
                old = host.snap()
                old_observer = observe_self(host.cpus[1])
                try:
                    rc, whole, raw, ru, evidence = sampled_child(
                        argv, env, wd, host, deadline, report, case, block)
                except Exception as exc:
                    try:
                        delta = host.delta(old, host.snap())
                    except Exception:
                        delta = {"reasons": ["host_delta_unavailable"]}
                    try:
                        obs = observer_delta(old_observer, observe_self(host.cpus[1]))
                    except Exception:
                        obs = {"unavailable": True}
                    report.event("child_abort", case=case, block=block, host=delta,
                                 observer_schedstat=obs, reason=type(exc).__name__)
                    raise
                new_observer = observe_self(host.cpus[1])
                obs = observer_delta(old_observer,new_observer)
                delta = host.delta(old, host.snap())
                report.event("child_exit", case=case, block=block, rc=rc,
                             whole_wall_ns=whole, cpu_user_s=ru.ru_utime, cpu_sys_s=ru.ru_stime,
                             voluntary_context_switches=ru.ru_nvcsw,
                             involuntary_context_switches=ru.ru_nivcsw,
                             host=delta, stdout_sha256=sha(raw), evidence=evidence,
                             observer_schedstat=obs)
                quiet_leaf(host.cgs[0])
                hold(rc == 0, "diagnostic_worker_nonzero")
                hold(len(raw) < 1024, "diagnostic_receipt_size")
                out = json.loads(raw)
                if case in P["case_receipts"]:
                    exp = P["case_receipts"][case]
                    val = worker_receipt(out, exp["reps"])
                    hold(val["units"] == exp["units"] and val["semantic_sha256"] == exp["digest"]
                         and val["peak_rss_bytes"] <= 8*1024**3
                         and val["native_cpu_ns"] <= int((ru.ru_utime + ru.ru_stime)*1e9)+1_000_000,
                         "diagnostic_product_receipt_mismatch")
                    out = val
                else:
                    n = 1 if case == "solo" else 2
                    values = [expected(P["synthetic_iterations_per_task"],
                                       P["synthetic_xor_constant"])]*n
                    hold(values == [P["synthetic_expected_value"]]*n, "synthetic_oracle_drift")
                    hold(out["tasks"] == n and
                         out["iterations_per_task"] == P["synthetic_iterations_per_task"] and
                         out["values"] == values and out["semantic_sha256"] ==
                         sha(json.dumps(values).encode()), "synthetic_receipt_mismatch")
                    out = {k:out[k] for k in ("tasks","iterations_per_task","values","native_wall_ns","semantic_sha256")}
                native = out["native_wall_ns"]
                hold(type(native) is int and 0 < native <= whole, "invalid_diagnostic_duration")
                leaf = delta["cgroup"][0]["pressure_delta_us"]
                some, full = leaf["some"]/delta["elapsed_us"], leaf["full"]/delta["elapsed_us"]
                reasons = delta["reasons"]
                expected_some = case in P["decision"]["elevated_cases"] and (
                    reasons == ["leaf_cpu_pressure_limit"] and some > 0.10 and full <= 0.02)
                status = "clean" if not reasons else "expected_some_pressure" if expected_some else "HOLD"
                kind = {"real16_cold": "real16", "tiny512": "tiny512"}.get(case, "synthetic")
                minimum = P["decision"][kind + "_min_native_wall_ms"]
                observer_fraction = obs["runtime_ns"] / whole
                if native < minimum * 1_000_000 or observer_fraction > P["decision"]["observer_cpu_fraction_max"]:
                    status = "HOLD"
                fraction = (ru.ru_utime + ru.ru_stime) * 1e9 / whole
                row = dict(case=case, block=block, position=position, status=status,
                           wait4_cpu_fraction=fraction, observer_cpu_fraction=observer_fraction,
                           leaf_some=some, leaf_full=full, native_wall_ns=native,
                           whole_wall_ns=whole, host_reasons=";".join(reasons), **evidence)
                report.row(row)
                report.event("diagnostic_observation", **row, receipt=out)
                hold(status != "HOLD", "unexpected_host_or_short_control")
            # Fixed cooldown, never wait adaptively for favorable readings.
            time.sleep(P["cooldown_seconds"])
    return decision(report.rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    a = p.parse_args()
    report = Report(a.root.resolve())
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGALRM, interrupt)
    try:
        report.event("start", plan_sha256=report.summary["plan_sha256"])
        supported = run(a.root.resolve(), report)
        status = "SUPPORTS_HYPOTHESIS" if supported else "HOLD"
        reason = "preregistered_conditions_met" if supported else "preregistered_conditions_unmet"
    except Exception as exc:
        status = "HOLD"
        reason = str(exc) if isinstance(exc, BenchmarkHoldError) else type(exc).__name__
        # Only controller-owned fixed reason labels, never workload stdout/errors.
        if len(reason) > 100 or not reason.replace("_", "").isalnum():
            reason = type(exc).__name__
    status = report.finish(status, reason)
    sys.exit(0 if status == "SUPPORTS_HYPOTHESIS" else 3)


if __name__ == "__main__":
    main()

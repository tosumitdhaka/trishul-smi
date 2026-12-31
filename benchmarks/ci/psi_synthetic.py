"""Fixed diagnostic integer work, no product imports or arbitrary commands."""
import argparse
import hashlib
import json
import os
import struct
import time
from pathlib import Path

PLAN = json.loads((Path(__file__).resolve().parent / "psi_plan.json").read_bytes())
N = PLAN["synthetic_iterations_per_task"]
X = PLAN["synthetic_xor_constant"]
MASK = (1 << 32) - 1


def work(n, xor):
    v = 0
    for i in range(n):
        v = (v + (i ^ xor)) & MASK
    return v


def expected(n, xor):
    # Independent closed-form count of set bits of i^xor in [0,n).
    total = 0
    for bit in range(32):
        k = 1 << bit
        ones = (n // (2 * k)) * k + max(0, n % (2 * k) - k)
        total += k * (n - ones if xor & k else ones)
    return total & MASK


def pair(worker, second):
    # Two processes, not threads under the GIL. The child stays in the
    # supervisor-owned fresh session/group; controller timeout handles either.
    ready_r, ready_w = os.pipe()
    go_r, go_w = os.pipe()
    ret_r, ret_w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            for fd in (ready_r, go_w, ret_r):
                os.close(fd)
            os.sched_setaffinity(0, {second})
            os.write(ready_w, b"1")
            assert os.read(go_r, 1) == b"1"
            v = work(N, X)
            os.write(ret_w, struct.pack("!I", v))
            os._exit(0)
        except BaseException:
            os._exit(3)
    for fd in (ready_w, go_r, ret_w):
        os.close(fd)
    try:
        os.sched_setaffinity(0, {worker})
        assert os.read(ready_r, 1) == b"1"
        start = time.monotonic_ns()
        os.write(go_w, b"1")
        v = work(N, X)
        out = os.read(ret_r, 4)
        _, status = os.waitpid(pid, 0)
        assert status == 0 and len(out) == 4
        return [v, struct.unpack("!I", out)[0]], time.monotonic_ns() - start
    finally:
        for fd in (ready_r, go_w, ret_r):
            os.close(fd)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--case", choices=("solo", "same_core", "spread"), required=True)
    p.add_argument("--worker", type=int, required=True)
    p.add_argument("--observer", type=int, required=True)
    a = p.parse_args()
    assert os.sched_getaffinity(0) == {a.worker} and a.worker != a.observer
    if a.case == "solo":
        st = time.monotonic_ns()
        values = [work(N, X)]
        elapsed = time.monotonic_ns() - st
    else:
        values, elapsed = pair(a.worker, a.worker if a.case == "same_core" else a.observer)
    assert expected(N, X) == PLAN["synthetic_expected_value"]
    assert values == [PLAN["synthetic_expected_value"]] * (1 if a.case == "solo" else 2)
    print(json.dumps({
        "tasks": len(values), "iterations_per_task": N, "values": values,
        "native_wall_ns": elapsed,
        "semantic_sha256": hashlib.sha256(json.dumps(values).encode()).hexdigest(),
    }, sort_keys=True))


if __name__ == "__main__":
    main()

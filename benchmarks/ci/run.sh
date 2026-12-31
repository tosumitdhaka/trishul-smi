#!/usr/bin/env bash
# One authorized canonical branch creation only. Never run from a fork or target ref.
set -euo pipefail
umask 022
: "${RUNNER_TEMP:?}" "${GITHUB_STEP_SUMMARY:?}" "${GITHUB_SHA:?}" "${GITHUB_WORKSPACE:?}"
stage=preparation
report="$RUNNER_TEMP/smi-bench-report"
mkdir -m 700 "$report"
stop_owned_unit() {
    # --collect may already have unloaded the exact transient unit. A failed
    # manager query is *not* proof that a workload stopped.
    local listing state
    listing=$(timeout --kill-after=2s 5s sudo -n systemctl list-units --all --plain --no-legend --no-pager "$active_unit") || return 1
    [[ -n $listing ]] || return 0
    timeout --kill-after=2s 15s sudo -n systemctl stop "$active_unit" >/dev/null 2>&1 || :
    listing=$(timeout --kill-after=2s 5s sudo -n systemctl list-units --all --plain --no-legend --no-pager "$active_unit") || return 1
    [[ -n $listing ]] || return 0
    state=$(timeout --kill-after=2s 5s sudo -n systemctl show --value --property=ActiveState "$active_unit") || return 1
    [[ $state == inactive || $state == failed ]]
}
export_work() {
    local status=$1 file
    if [[ -n "${active_unit:-}" ]]; then
        if ! stop_owned_unit; then
            echo '{"stage":"service_cleanup_unconfirmed","exit_code":3}' > "$report/workflow.json"; return 3
        fi
    fi
    # Never cat a workload-controlled file as root. The worker UID reads allowlisted
    # regular files via no-follow directory handles, without its old environment.
    if [[ -n "${root:-}" && -d "$root/measure" ]]; then
        for file in correctness.json summary.md summary.json rows.csv events.jsonl; do
            if sudo -n -u nobody -- env -i PATH=/usr/bin:/bin /usr/bin/python3 -I "$root/harness/export.py" "$root" "$file" > "$report/$file.part"; then
                mv "$report/$file.part" "$report/$file"
            else
                unlink "$report/$file.part"
            fi
        done
    fi
    if [[ -f "$report/summary.json" ]]; then /usr/bin/python3 -I "$HERE/render.py" "$report/summary.json" >> "$GITHUB_STEP_SUMMARY"; fi
    printf '{"stage":"%s","exit_code":%s}\n' "$stage" "$status" > "$report/workflow.json"
    if [[ $stage == no_recent_source_change ]]; then
        echo "Scheduled comparison skipped: no relevant changes in the last seven days." >> "$GITHUB_STEP_SUMMARY"
    elif [[ $status == 0 ]]; then
        printf 'Benchmark finished. See the paired metrics, sample counts and limits in the benchmark artifact.\n' >> "$GITHUB_STEP_SUMMARY"
    else
        printf 'No benchmark clearance: %s exited %s. See the recorded evidence; do not rerun to green.\n' "$stage" "$status" >> "$GITHUB_STEP_SUMMARY"
    fi
}
trap 's=$?; trap - EXIT; export_work "$s" || s=3; exit "$s"' EXIT
trap 'exit 3' HUP INT TERM
HERE="$GITHUB_WORKSPACE/benchmarks/ci"
PY=$(command -v python3)
[[ "$GITHUB_REPOSITORY" == tosumitdhaka/trishul-smi && "$GITHUB_REF" == refs/heads/bench/python-smi-v063-20261231t0613z ]]
[[ "$GITHUB_EVENT_NAME" == push && "$PROFILE" == full ]]
[[ "$CANDIDATE" == affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b && "$BASELINE" == v0.6.2 ]]
# The exact branch may be created only once, not advanced or rerun.
stage=launch_identity
"$PY" -I - <<'CHECK_PUSH' || exit 3
import json, os
from pathlib import Path
p = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
assert p["created"] is True and p["deleted"] is False
assert p["before"] == "0" * 40
assert p["after"] == os.environ["GITHUB_SHA"]
assert p["ref"] == os.environ["GITHUB_REF"]
assert p["repository"]["full_name"] == "tosumitdhaka/trishul-smi"
CHECK_PUSH
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]]
# Preserve prior adverse data: this workflow does not rerun the same run id.
[[ "$GITHUB_RUN_ATTEMPT" == 1 ]] || { stage=rerun_refused; exit 3; }
stage=host_preflight
[[ ${BENCH_RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 && ${ImageOS:-} == ubuntu24 && -n ${ImageVersion:-} ]] || exit 3
cpus=$("$PY" -I - <<'PY'
from pathlib import Path
import os,shutil,platform
assert platform.system()=="Linux" and platform.machine()=="x86_64"
osrel=platform.freedesktop_os_release()
assert (osrel["ID"],osrel["VERSION_ID"])==("ubuntu","24.04")
assert shutil.disk_usage("/opt").free>=6*1024**3
eligible={}
for i in sorted(os.sched_getaffinity(0)):
    b=Path(f"/sys/devices/system/cpu/cpu{i}/topology")
    k=tuple((b/f).read_text().strip() for f in ("physical_package_id","core_id"))
    eligible.setdefault(k,i)
assert len(eligible)>=2, "two distinct visible cores required"
print(",".join(map(str,list(eligible.values())[:2])))
PY
) || exit 3
[[ "$cpus" =~ ^[0-9]+,[0-9]+$ ]]
stage=resolve_refs
tmp=$(mktemp -d "$RUNNER_TEMP/smi-bench-stage.XXXXXXXX")
if ! "$PY" -I "$HERE/bench_refs.py" --git-dir "$GITHUB_WORKSPACE" --repo tosumitdhaka/trishul-smi \
    --default-sha "$GITHUB_SHA" --candidate "${CANDIDATE:-auto}" --baseline "${BASELINE:-previous}" --out "$tmp/refs.json"; then
    if [[ -f "$tmp/refs.json" ]]; then cp "$tmp/refs.json" "$report/refs.json"; fi
    exit 3
fi
cp "$tmp/refs.json" "$report/refs.json"
stage=exact_release_binding
"$PY" -I - "$tmp/refs.json" <<'CHECK_REFS' || exit 3
import json, sys
from pathlib import Path
r = json.loads(Path(sys.argv[1]).read_bytes())
assert r["repo"] == "tosumitdhaka/trishul-smi"
assert r["candidate"]["sha"] == "affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b"
b = r["baseline"]
assert b["sha"] == "ba19baf6814e4ab5d853ad161c8abfc10cf50baf"
assert b["tag"] == "v0.6.2" and b["release_id"] and b["published_at"]
CHECK_REFS
stage=stage_public_inputs
export HARNESS_SHA="$GITHUB_SHA"
if [[ "$PROFILE" == full ]]; then stagecap=12m; buildcap=300; checkcap=600; else stagecap=5m; buildcap=180; checkcap=180; fi
timeout --kill-after=5s "$stagecap" "$PY" -I "$HERE/stage.py" --refs "$tmp/refs.json" --repo "$GITHUB_WORKSPACE" --dest "$tmp/input" --profile "$PROFILE" || exit 3
root=$(sudo -n mktemp -d /opt/trishul-smi-bench.XXXXXXXX)
sudo -n chmod 755 "$root"
sudo -n cp -R --no-preserve=ownership "$HERE" "$root/harness"
sudo -n cp -R --no-preserve=ownership "$tmp/input" "$root/input"
for dir in build-A build-B measure; do sudo -n install -d -m 0755 -o nobody -g nogroup "$root/$dir"; done
lib=$("$PY" -I -c 'from pathlib import Path;import sys;p=Path(sys.base_prefix).resolve()/sys.platlibdir;assert p.is_dir() and ":" not in str(p);print(p)')
unit() {
    local scope=$1 wd=$2 cap=$3 rc=0
    shift 3
    active_unit="smi-benchmark-$GITHUB_RUN_ID-$scope.service"
    # The workload is not the passwordless-sudo Actions account. No downloaded
    # code has run until after the trusted controller and immutable inputs are sealed.
    sudo -n systemd-run --quiet --collect --wait --unit="$active_unit" \
        -p Type=exec -p User=nobody -p Group=nogroup -p NoNewPrivileges=yes -p 'CapabilityBoundingSet=' \
        -p 'AmbientCapabilities=' -p KillMode=control-group -p TimeoutStartSec=30s -p TimeoutStopSec=5s -p "RuntimeMaxSec=$cap" \
        -p "WorkingDirectory=$wd" -p "ReadWritePaths=$wd" -p ProtectSystem=strict -p ProtectHome=yes \
        -p PrivateNetwork=yes -p PrivateTmp=yes -p PrivateDevices=yes -p PrivateIPC=yes \
        -p ProtectKernelTunables=yes -p ProtectControlGroups=yes -p ProtectProc=invisible \
        -p 'RestrictAddressFamilies=AF_UNIX' -p 'InaccessiblePaths=-/run/docker.sock -/run/containerd -/run/dbus -/run/systemd/private' \
        -p CPUAccounting=yes -p CPUQuota=200% -p MemoryMax=8589934592 -p MemorySwapMax=0 -p "AllowedCPUs=$cpus" -p TasksMax=128 \
        -p StandardOutput=null -p StandardError=null \
        /usr/bin/env -i HOME="$wd" PATH=/usr/bin:/bin LC_ALL=C.UTF-8 TZ=UTC LD_LIBRARY_PATH="$lib" \
        TRISHUL_BENCH_SERVICE=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$@" || rc=$?
    if (( rc != 0 )); then
        stop_owned_unit || return 3
    fi
    active_unit=""
    return "$rc"
}
for arm in A B; do
    stage="build_$arm"
    unit "build-$arm" "$root/build-$arm" "$buildcap" "$PY" -I -B "$root/harness/build_arm.py" \
        --input "$root/input" --arm "$arm" --out "$root/build-$arm" --profile "$PROFILE" || exit 3
done
stage=correctness_and_same_work
unit prepare "$root/measure" "$checkcap" "$PY" -I -B "$root/harness/compose.py" --root "$root" --profile "$PROFILE" || exit 3
stage=measurement
if [[ "$PROFILE" == smoke ]]; then cap=900; else cap=3960; fi
unit measure "$root/measure" "$cap" "$PY" -I -B "$root/harness/bench_core.py" \
    --manifest "$root/measure/stage.json" --profile "$PROFILE" --out "$root/measure/receipts" || exit $?
stage=completed

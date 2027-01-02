#!/usr/bin/env bash
# Trusted main-branch harness only. Never run this launcher from a fork or target ref.
set -euo pipefail
umask 022
: "${RUNNER_TEMP:?}" "${GITHUB_STEP_SUMMARY:?}" "${GITHUB_SHA:?}" "${GITHUB_WORKSPACE:?}"
stage=preparation
report="$RUNNER_TEMP/smi-bench-report"
phase=${1:?expected preflight or compare}
case "$phase" in
    preflight) mkdir -m 700 "$report";;
    compare) [[ -d $report && ! -L $report ]];;
    *) exit 3;;
esac
# The API credential belongs only to the separate, short-lived resolver step.
[[ -z ${BENCH_REF_TOKEN+x} ]] || exit 3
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
    local status=$1 file disposition
    if [[ $status != 0 ]]; then disposition=HOLD; elif [[ $stage == skip_* ]]; then disposition=SKIP; else disposition=COMPLETED; fi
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
    printf '{"stage":"%s","status":"%s","exit_code":%s}\n' "$stage" "$disposition" "$status" > "$report/workflow.json"
    if [[ $disposition == SKIP ]]; then
        printf 'Benchmark SKIP (%s): zero timing samples; not a performance pass. See policy receipts.\n' "$stage" >> "$GITHUB_STEP_SUMMARY"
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
[[ "$GITHUB_REPOSITORY" == tosumitdhaka/trishul-smi && "$GITHUB_REF" == refs/heads/main ]]
[[ "$GITHUB_EVENT_NAME" == workflow_dispatch || "$GITHUB_EVENT_NAME" == push || "$GITHUB_EVENT_NAME" == schedule ]]
[[ "$PROFILE" == smoke || "$PROFILE" == full ]]
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]]
# Preserve prior adverse data: this workflow does not rerun the same run id.
[[ "$GITHUB_RUN_ATTEMPT" == 1 ]] || { stage=rerun_refused; exit 3; }
policy() {
    local phase=$1 rc=0; shift
    "$PY" -I "$HERE/auto_policy.py" --repo-dir "$GITHUB_WORKSPACE" --event "$GITHUB_EVENT_NAME" --sha "$GITHUB_SHA" --out "$report/policy-$phase.json" "$@" || rc=$?
    case $rc in 0) return 0;; 10) stage=skip_$phase; exit 0;; *) stage=policy_$phase; exit 3;; esac
}
if [[ $phase == preflight ]]; then
stage=host_preflight
[[ ${BENCH_RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 && ${ImageOS:-} == ubuntu24 && -n ${ImageVersion:-} ]] || exit 3
stage=event_policy
policy event --event-file "${GITHUB_EVENT_PATH:?}"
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
printf 'cpus=%s\n' "$cpus" >> "${GITHUB_OUTPUT:?}"
# No terminal receipt yet: the credential-scoped resolver runs in the next step.
trap - EXIT
exit 0
fi
cpus=${BENCH_CPUS:?}
[[ $cpus =~ ^[0-9]+,[0-9]+$ && -f "$report/refs.json" && ! -L "$report/refs.json" ]]
policy selected --refs "$report/refs.json"
tmp=$(mktemp -d "$RUNNER_TEMP/smi-bench-stage.XXXXXXXX")
stage=stage_public_inputs
export HARNESS_SHA="$GITHUB_SHA"
stagecap=12m; buildcap=300; checkcap=600  # both profiles stage the frozen real16 sentinel
timeout --kill-after=5s "$stagecap" "$PY" -I "$HERE/stage.py" --refs "$report/refs.json" --selection-policy "$report/policy-selected.json" --repo "$GITHUB_WORKSPACE" --dest "$tmp/input" --profile "$PROFILE" || exit 3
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

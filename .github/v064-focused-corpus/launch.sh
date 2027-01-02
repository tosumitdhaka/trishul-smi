#!/usr/bin/env bash
# One prospective correctness-only comparison. No timing or second attempt.
set -euo pipefail
umask 077
mode="${1:-}"
[[ "$mode" == strict || "$mode" == permissive ]]
# Shared fixed work cutoff, with separate bounded adverse-artifact export reserve.
deadline=$((SECONDS+6600))
: "${RUNNER_TEMP:?}" "${GITHUB_WORKSPACE:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_SHA:?}"
[[ "${CORPUS_RUNNER_ENVIRONMENT:-}" == github-hosted && "${RUNNER_OS:-}" == Linux && "${RUNNER_ARCH:-}" == X64 && "${ImageOS:-}" == ubuntu24 && -n "${ImageVersion:-}" ]]
[[ "$GITHUB_REPOSITORY" == tosumitdhaka/trishul-smi && "$GITHUB_REF" == refs/heads/ci/v064-formatter-only-corpus-20270102 && "$GITHUB_EVENT_NAME" == push && "$GITHUB_RUN_ATTEMPT" == 1 && "$GITHUB_RUN_ID" =~ ^[0-9]+$ ]]
HERE="$GITHUB_WORKSPACE/.github/v064-focused-corpus"
[[ -f "$HERE/FINAL_REVIEWED_METHOD" && "$(<"$HERE/FINAL_REVIEWED_METHOD")" == "TSMI_V064_FORMATTER_CORPUS_METHOD_FROZEN" ]]
source_ref=$(/usr/bin/python3 -I -c 'import json,re,sys; x=json.load(open(sys.argv[1]))["candidate"]["commit"]; assert re.fullmatch("[0-9a-f]{40}",x); print(x)' "$HERE/case.json")
report="$RUNNER_TEMP/tsmi-corpus-proof-report"
mkdir -m 700 -- "$report"
stage=host_preflight
root=""
audit_user="tsmiaudit-$GITHUB_RUN_ID"
user_a="tsmia-$GITHUB_RUN_ID"
user_b="tsmib-$GITHUB_RUN_ID"
active_units=()
audit_started=0
finalize_attempted=0
stop_unit() {
    local unit="$1" listing state
    listing=$(timeout --kill-after=2s 5s sudo -n systemctl list-units --all --plain --no-legend --no-pager "$unit") || return 1
    [[ -n "$listing" ]] || return 0
    timeout --kill-after=2s 15s sudo -n systemctl stop "$unit" >/dev/null 2>&1 || :
    listing=$(timeout --kill-after=2s 5s sudo -n systemctl list-units --all --plain --no-legend --no-pager "$unit") || return 1
    [[ -n "$listing" ]] || return 0
    state=$(timeout --kill-after=2s 5s sudo -n systemctl show --value --property=ActiveState "$unit") || return 1
    [[ "$state" == inactive || "$state" == failed ]]
}
uid_quiet() {
    local u="$1" rc=0
    id "$u" >/dev/null 2>&1 || return 1
    pgrep -u "$u" >/dev/null 2>&1 || rc=$?
    [[ "$rc" == 1 ]]
}
pair_quiet() {
    local name
    for name in "${active_units[@]}"; do stop_unit "$name" || return 1; done
    uid_quiet "$user_a" && uid_quiet "$user_b" && uid_quiet "$audit_user"
}
grant_audit() {
    # Both arm units are terminal and all three UIDs have no processes; no
    # untrusted writer can replace these paths while the ACLs are changed.
    pair_quiet
    sudo -n /usr/bin/python3 -I - "$root" "$audit_user" "$user_a" "$user_b" "$1" >/dev/null 2>&1 <<'PYACL'
import os,pwd,stat,subprocess,sys
from pathlib import Path
root,audit,ua,ub,batch=sys.argv[1:]
r=Path(root)
assert r.parent==Path("/opt") and r.name.startswith("tsmi-corpus-")
assert batch=="build" or (len(batch)==2 and batch.isascii() and batch.isdigit() and int(batch)<10)
def checked_stable(q,u,dev):
    # lstat in component order while all three UIDs are quiescent. Never
    # follow intermediate symlinks or forward raw data to the root process.
    chain=[]; node=q
    for name in ("batch-00","home",".cache","trishul-smi","lark"):
        node=node/name; v=os.lstat(node)
        assert stat.S_ISDIR(v.st_mode) and v.st_uid==u and v.st_dev==dev
        chain.append(node)
    expected={"smiv1_py312_lark1.3.1_9040046ce3ff.lalr","smiv2_py312_lark1.3.1_b8668d1ab712.lalr"}
    leaves=list(node.iterdir())
    assert {f.name for f in leaves}==expected
    for f in leaves:
        v=os.lstat(f)
        assert stat.S_ISREG(v.st_mode) and v.st_nlink==1 and v.st_uid==u and v.st_dev==dev and 0<v.st_size<=128*1024**2
    return chain
uid=pwd.getpwnam(audit).pw_uid
assert uid>0
st=os.lstat(r)
assert stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022
for arm,user in (("A",ua),("B",ub)):
    u=pwd.getpwnam(user).pw_uid
    assert u>0 and u!=uid
    q=r/arm
    st=os.lstat(q)
    assert stat.S_ISDIR(st.st_mode) and st.st_uid==u and st.st_dev==os.lstat(r).st_dev
    dev=st.st_dev
    paths=[q/"build.json"] if batch=="build" else [q/"cache",q/"grammar",q/("batch-"+batch)]
    stable=[]
    if batch!="build":
        stable=checked_stable(q,u,dev)
        if batch!="00":paths.append(stable[-1])
    count=size=0
    for path in paths:
        st=os.lstat(path)
        assert st.st_uid==u and st.st_dev==dev
        if batch=="build":
            assert stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=1024**2
            continue
        assert stat.S_ISDIR(st.st_mode)
        # lstat all entries including directories (walk never follows links);
        # reject non-regular files, hardlinks, mounts, foreign owners, etc.
        for d,dirs,files,fd in os.fwalk(path,topdown=True,follow_symlinks=False):
            s=os.fstat(fd)
            assert stat.S_ISDIR(s.st_mode) and s.st_uid==u and s.st_dev==dev
            for name in dirs+files:
                t=os.stat(name,dir_fd=fd,follow_symlinks=False)
                assert t.st_dev==dev and t.st_uid==u
                if name in dirs: assert stat.S_ISDIR(t.st_mode)
                else:
                    assert stat.S_ISREG(t.st_mode) and t.st_nlink==1 and t.st_size<=128*1024**2
                    size+=t.st_size
                count+=1
                assert count<=50000 and size<=3*1024**3
    # All paths physically verified and UIDs sealed by no live processes;
    # setfacl -P never follows symbolic links. Only comparator read/traverse.
    subprocess.run(["/usr/bin/setfacl","-m",f"u:{audit}:--x","--",str(q)],check=True)
    # Batch00 was audited as a whole. On later batches the retained old HOME
    # chain receives traverse only, and its two checked parser files read only.
    # This is distinct from the snapshot, cumulative native cache and CURRENT
    # batch outputs, all still independently inventoried and checked.
    if stable and batch!="00":
        for parent in stable[:-1]:
            subprocess.run(["/usr/bin/setfacl","-m",f"u:{audit}:--x","--",str(parent)],check=True)
    for path in paths:
        args=["/usr/bin/setfacl","-m",f"u:{audit}:r--","--",str(path)] if batch=="build" else ["/usr/bin/setfacl","-R","-P","-m",f"u:{audit}:rX","--",str(path)]
        subprocess.run(args,check=True)
PYACL
    uid_quiet "$user_a" && uid_quiet "$user_b" && uid_quiet "$audit_user"
}
cleanup() {
    local rc="$1" disposition=HOLD unit export_cap
    trap - EXIT HUP INT TERM
    for unit in "${active_units[@]}"; do
        stop_unit "$unit" || { rc=3; stage=service_cleanup_unconfirmed; }
    done
    if [[ "$audit_started" == 1 ]] && ! { uid_quiet "$user_a" && uid_quiet "$user_b" && uid_quiet "$audit_user"; }; then
        rc=3; stage=service_cleanup_unconfirmed
    fi
    # A failed arm or audit may leave earlier sanitized receipts. Finalize
    # those once only, without rerunning any arm or any failed full finalizer.
    if [[ "$rc" != 0 && "$stage" != service_cleanup_unconfirmed && "$audit_started" == 1 && "$finalize_attempted" == 0 ]]; then
        finalize_attempted=1
        active_units=()
        if single partial-finalize "$audit_user" "$root/audit" "$cpus_a" 120 audit "$PY" -I -B "$root/harness/corpus_job.py" finalize --report "$root/audit" --mode "$mode"; then :; fi
        for unit in "${active_units[@]}"; do
            stop_unit "$unit" || { rc=3; stage=service_cleanup_unconfirmed; }
        done
    fi
    [[ "$rc" != 0 ]] || disposition=COMPLETED
    if [[ -n "$root" && "$stage" != service_cleanup_unconfirmed ]] && sudo -n test -d "$root/audit"; then
        # A failed setup can still have no ZIP. Export only the finalized fixed,
        # bounded, independently reviewed sanitized artifact, never raw files.
        # Restore full reviewed exporter budget on ordinary completion; reserve
        # >3 minutes for artifact upload inside the immutable 120-minute job.
        export_cap=$((7000-SECONDS)); if ((export_cap>600)); then export_cap=600; fi
        if ((export_cap>0)) && uid_quiet "$user_a" && uid_quiet "$user_b" && uid_quiet "$audit_user" &&
            sudo -n systemd-run --quiet --pipe --collect --wait --unit="tsmi-corpus-$GITHUB_RUN_ID-export.service" \
                -p Type=exec -p "User=$audit_user" -p "Group=$audit_user" \
                -p NoNewPrivileges=yes -p 'CapabilityBoundingSet=' -p 'AmbientCapabilities=' \
                -p KillMode=control-group -p TimeoutStartSec=30s -p TimeoutStopSec=5s -p "RuntimeMaxSec=$export_cap" \
                -p "WorkingDirectory=$root/audit" -p ProtectSystem=strict -p ProtectHome=yes \
                -p PrivateNetwork=yes -p PrivateTmp=yes -p PrivateDevices=yes -p PrivateIPC=yes \
                -p ProtectKernelTunables=yes -p ProtectControlGroups=yes -p ProtectProc=invisible \
                -p 'RestrictAddressFamilies=AF_UNIX' -p "InaccessiblePaths=$root/A $root/B -/run/docker.sock -/run/containerd -/run/dbus -/run/systemd/private" \
                -p CPUAccounting=yes -p CPUQuota=200% -p MemoryMax=6442450944 -p MemorySwapMax=0 \
                -p LimitAS=4294967296 -p "AllowedCPUs=$cpus_a" -p TasksMax=32 \
                /usr/bin/env -i HOME=/nonexistent PATH=/usr/bin:/bin LC_ALL=C.UTF-8 TZ=UTC LD_LIBRARY_PATH="$lib" "$PY" -I -B "$root/harness/safe_export.py" "$root/audit" "$mode" "$GITHUB_RUN_ID" "$GITHUB_SHA" \
                > "$report/sanitized-evidence.zip.part" 2>/dev/null &&
            uid_quiet "$audit_user"; then
            mv -- "$report/sanitized-evidence.zip.part" "$report/sanitized-evidence.zip"
            (cd "$report" && sha256sum sanitized-evidence.zip > EVIDENCE.sha256)
        else
            [[ ! -e "$report/sanitized-evidence.zip.part" ]] || unlink "$report/sanitized-evidence.zip.part"
            [[ "$rc" != 0 ]] || { rc=3; disposition=HOLD; stage=sanitized_export_failed; }
        fi
    fi
    # Only fixed stage codes and numeric exit status; no raw exception traces.
    printf '{"status":"%s","stage":"%s","exit_code":%s,"run_id":%s,"attempt":1,"scheme":"correctness_only","candidate":"%s","baseline":"dd82e3d6104f3a37abb65ecd673b860fecdd628f","mode":"%s","profile":"paired_full_corpus"}\n' "$disposition" "$stage" "$rc" "$GITHUB_RUN_ID" "$source_ref" "$mode" > "$report/workflow.json"
    exit "$rc"
}
trap 'cleanup "$?"' EXIT
trap 'exit 3' HUP INT TERM
PY=$(command -v python3)
command -v setfacl >/dev/null && command -v systemd-run >/dev/null
sudo -n true
# Independent paired correctness workers, not timing qualification. Two disjoint
# visible logical CPU pairs, 4GiB per-process AS, 6GiB per-arm service.
profiles=$("$PY" -I - <<'PY'
import os, platform, shutil
from pathlib import Path
assert platform.system()=="Linux" and platform.machine()=="x86_64"
assert platform.freedesktop_os_release()["VERSION_ID"]=="24.04"
cpus=sorted(os.sched_getaffinity(0))
assert len(cpus)>=4
mem=int(next(l.split()[1] for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal:")))*1024
free=shutil.disk_usage("/opt").free
assert mem>=13*1024**3 and free>=6*1024**3
print(",".join(map(str,cpus[:2])),",".join(map(str,cpus[2:4])),mem,free)
PY
)
read -r cpus_a cpus_b host_mem host_free <<< "$profiles"
[[ "$cpus_a" =~ ^[0-9]+,[0-9]+$ && "$cpus_b" =~ ^[0-9]+,[0-9]+$ && "$host_mem" =~ ^[0-9]+$ && "$host_free" =~ ^[0-9]+$ ]]
lib=$("$PY" -I -c 'from pathlib import Path;import sys;p=Path(sys.base_prefix).resolve()/sys.platlibdir;assert p.is_dir() and ":" not in str(p);print(p)')
stage=public_staging
tmp=$(mktemp -d "$RUNNER_TEMP/tsmi-corpus-input.XXXXXXXX")
mkdir -m 700 "$tmp/home"
timeout --kill-after=5s 15m env -i HOME="$tmp/home" PATH=/usr/bin:/bin LC_ALL=C.UTF-8 TZ=UTC LD_LIBRARY_PATH="$lib" CORPUS_RUN_ID="$GITHUB_RUN_ID" CORPUS_RUN_ATTEMPT="$GITHUB_RUN_ATTEMPT" CORPUS_WORKFLOW_SHA="$GITHUB_SHA" CORPUS_IMAGE_VERSION="$ImageVersion" CORPUS_RUNNER_ENVIRONMENT="$CORPUS_RUNNER_ENVIRONMENT" CORPUS_CPU_A="$cpus_a" CORPUS_CPU_B="$cpus_b" CORPUS_HOST_MEM="$host_mem" CORPUS_HOST_FREE="$host_free" "$PY" -I -B "$HERE/stage_inputs.py" --repo "$GITHUB_WORKSPACE" --dest "$tmp/input" >/dev/null 2>&1
root=$(sudo -n mktemp -d "/opt/tsmi-corpus-$GITHUB_RUN_ID.XXXXXXXX")
sudo -n chmod 755 "$root"
sudo -n cp -R --no-preserve=ownership "$tmp/input" "$root/input"
sudo -n cp -R --no-preserve=ownership "$HERE" "$root/harness"
sudo -n cp -R --no-preserve=ownership "$GITHUB_WORKSPACE/benchmarks/ci" "$root/trusted-ci"
# Dedicated ephemeral service users; no credentials or login shell. Fail if
# identities unexpectedly pre-exist, rather than reusing accounts.
for u in "$user_a" "$user_b" "$audit_user"; do
    if id "$u" >/dev/null 2>&1; then stage=unexpected_service_user; exit 3; fi
    sudo -n useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$u"
done
sudo -n install -d -m 700 -o "$user_a" -g "$user_a" "$root/A"
sudo -n install -d -m 700 -o "$user_b" -g "$user_b" "$root/B"
sudo -n install -d -m 700 -o "$audit_user" -g "$audit_user" "$root/audit"
# Root-owned public stage and trusted code copied from canonical first-ref.
# Copy only known regular input and reviewed files; read access for workers,
# no writable execution path in sealed input/harness/trusted-ci.
sudo -n chmod -R a+rX -- "$root/input" "$root/harness" "$root/trusted-ci"
sudo -n chmod -R a-w -- "$root/input" "$root/harness" "$root/trusted-ci"
unit() {
    local scope="$1" username="$2" wd="$3" cpus="$4" cap="$5" policy="$6"
    shift 6
    if [[ "$scope" != partial-finalize ]]; then
        local remain=$((deadline-SECONDS))
        ((remain>0)) || return 3
        if ((cap>remain)); then cap=$remain; fi
    fi
    local ro=() hide="-/run/docker.sock -/run/containerd -/run/dbus -/run/systemd/private"
    case "$policy" in
      build-A) hide+=" $root/B $root/audit" ;;
      build-B) hide+=" $root/A $root/audit" ;;
      corpus-A) hide+=" $root/B $root/audit"; ro=(-p "ReadOnlyPaths=$root/A/runtime $root/A/builder $root/A/dist $root/A/src $root/A/build.json") ;;
      corpus-B) hide+=" $root/A $root/audit"; ro=(-p "ReadOnlyPaths=$root/B/runtime $root/B/builder $root/B/dist $root/B/src $root/B/build.json") ;;
      audit) ;;
      *) return 3 ;;
    esac
    sudo -n systemd-run --quiet --collect --wait --unit="tsmi-corpus-$GITHUB_RUN_ID-$scope.service" \
        -p Type=exec -p "User=$username" -p "Group=$username" -p NoNewPrivileges=yes \
        -p 'CapabilityBoundingSet=' -p 'AmbientCapabilities=' -p KillMode=control-group \
        -p TimeoutStartSec=30s -p TimeoutStopSec=5s -p "RuntimeMaxSec=$cap" \
        -p "WorkingDirectory=$wd" -p "ReadWritePaths=$wd" -p ProtectSystem=strict -p ProtectHome=yes \
        -p PrivateNetwork=yes -p PrivateTmp=yes -p PrivateDevices=yes -p PrivateIPC=yes \
        -p ProtectKernelTunables=yes -p ProtectControlGroups=yes -p ProtectProc=invisible \
        -p 'RestrictAddressFamilies=AF_UNIX' -p "InaccessiblePaths=$hide" \
        -p CPUAccounting=yes -p CPUQuota=200% -p MemoryMax=6442450944 -p MemorySwapMax=0 \
        -p LimitAS=4294967296 -p "AllowedCPUs=$cpus" -p TasksMax=128 \
        -p StandardOutput=null -p StandardError=null "${ro[@]}" \
        /usr/bin/env -i HOME="$wd/home" PATH=/usr/bin:/bin LC_ALL=C.UTF-8 TZ=UTC LD_LIBRARY_PATH="$lib" \
        PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$@"
}
single() {
    local scope="$1"
    active_units+=("tsmi-corpus-$GITHUB_RUN_ID-$scope.service")
    unit "$@"
}
build_arm_job() {
    local arm="$1" u="$2" cpus="$3"
    unit "build-$arm" "$u" "$root/$arm" "$cpus" 600 "build-$arm" "$PY" -I -B "$root/harness/build_source.py" --trusted-ci "$root/trusted-ci" --input "$root/input" --work "$root/$arm" --arm "$arm"
}
arm_failure() {
    local failed="$1" rc="$2" which="unknown" reason="service_or_unclassified"
    [[ "$stage" == paired_batch_?? ]] || return 0
    if [[ "$failed" == "$a_pid" ]]; then which=A
    elif [[ "$failed" == "$b_pid" ]]; then which=B; fi
    case "$rc" in
        41) reason=order;; 42) reason=fresh_state;; 43) reason=grammar_inventory;;
        44) reason=grammar_header;; 45) reason=warm_grammar_precheck;; 46) reason=runtime_affinity;;
        47) reason=compiler_child_exit;; 48) reason=warm_grammar_postcheck;; 49) reason=other_worker_exception;;
    esac
    stage="${stage}_${which}_${reason}"
}
pair_wait() {
    local pid1="$1" pid2="$2" finished="" rc=0
    wait -n -p finished "$pid1" "$pid2" || rc=$?
    if [[ "$rc" != 0 ]]; then
        arm_failure "${finished:-unknown}" "$rc"
        # Stop only the two reviewed transient unit names before waiting.
        for name in "${active_units[@]}"; do stop_unit "$name" || :; done
        wait "$pid1" || :; wait "$pid2" || :
        return 3
    fi
    if [[ "$finished" == "$pid1" ]]; then wait "$pid2" || { rc=$?; arm_failure "$pid2" "$rc"; return 3; }
    elif [[ "$finished" == "$pid2" ]]; then wait "$pid1" || { rc=$?; arm_failure "$pid1" "$rc"; return 3; }
    else return 3
    fi
}
stage=offline_build
active_units=("tsmi-corpus-$GITHUB_RUN_ID-build-A.service" "tsmi-corpus-$GITHUB_RUN_ID-build-B.service")
build_arm_job A "$user_a" "$cpus_a" & a_pid=$!
build_arm_job B "$user_b" "$cpus_b" & b_pid=$!
pair_wait "$a_pid" "$b_pid"
# Grant the trusted comparator traversal and read-only access only after the
# workers have exited; never grant one arm access to the other's evidence.
grant_audit build
batch_arm() {
    local arm="$1" u="$2" cpus="$3" batch="$4"
    unit "batch-$batch-$arm" "$u" "$root/$arm" "$cpus" 600 "corpus-$arm" "$root/$arm/runtime/bin/python" -I -B "$root/harness/corpus_job.py" arm-batch --arm "$arm" --batch "$batch" --input "$root/input" --work "$root/$arm" --mode "$mode" --seconds 590
}
resource_check() {
    # Between-batch observation, not a filesystem quota.
    sudo -n /usr/bin/python3 -I - "$root" <<'PY'
import shutil,subprocess,sys
root=sys.argv[1]
assert shutil.disk_usage(root).free>=2*1024**3
v=subprocess.check_output(["du","-sb","--",root],stderr=subprocess.DEVNULL,text=True)
assert int(v.split()[0])<=6*1024**3
PY
    ((SECONDS < deadline))
}
for index in {0..9}; do
    printf -v nn '%02d' "$index"
    stage="resource_before_batch_$nn"
    resource_check
    stage="paired_batch_$nn"
    # Both real source-pinned arms count all direct outcomes; no reconstruction.
    active_units=("tsmi-corpus-$GITHUB_RUN_ID-batch-$index-A.service" "tsmi-corpus-$GITHUB_RUN_ID-batch-$index-B.service")
    batch_arm A "$user_a" "$cpus_a" "$index" & a_pid=$!
    batch_arm B "$user_b" "$cpus_b" "$index" & b_pid=$!
    pair_wait "$a_pid" "$b_pid"
    stage="audit_batch_$nn"
    grant_audit "$nn"
    active_units=()
    audit_started=1
    single "audit-$index" "$audit_user" "$root/audit" "$cpus_a" 600 audit "$PY" -I -B "$root/harness/corpus_job.py" audit-batch --batch "$index" --input "$root/input" --arm-a "$root/A" --arm-b "$root/B" --report "$root/audit" --mode "$mode"
    # Every fresh release batch must independently match frozen historical commitments.
done
stage=finalize
resource_check
active_units=()
finalize_attempted=1
single final-audit "$audit_user" "$root/audit" "$cpus_a" 600 audit "$PY" -I -B "$root/harness/corpus_job.py" finalize --report "$root/audit" --mode "$mode"
stage=completed

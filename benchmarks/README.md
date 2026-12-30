# Python SMI hosted release benchmark

Once this workflow is on main, use **Actions → Hosted release benchmark → Run workflow**, choosing **main** for the workflow. You can compare an unreleased commit with the previous release without changing either checkout or publishing anything.

| Input | Default | Example |
| --- | --- | --- |
| Candidate | `auto`: the workflow's immutable main commit | Reviewed canonical 40-character SHA or `v0.6.2` |
| Baseline | `previous`: highest published stable version strictly preceding a tagged candidate on its ancestry; latest eligible stable ancestor for an unreleased candidate | `v0.6.1` or a full canonical SHA |
| Profile | `smoke`: two descriptive cells plus correctness checks | `full` for a pre-release comparison |

Both arms run **serially on the same fresh, standard public GitHub-hosted `ubuntu-24.04` x64 VM**. No private runner, hardware billing option, third-party service, publication token or production system is involved. The workflow is intentionally not a required check: it establishes evidence, not automatic clearance for a release.

## What runs

* Relevant main pushes run smoke. Monday's scheduled full comparison skips when main has had no relevant changes in the previous seven days. Maintainers can run either profile manually against reviewed canonical commits. Pull requests only validate the benchmark scripts and offline unit tests, never execute the target on a privileged workflow. Manual dispatch requires that the workflow already exists on the default branch. No `pull_request_target`, cross-workflow artifacts or workflow caches are used.
* Only stable GitHub Releases (non-draft, non-prerelease, published, semantic version, reachable from canonical branches) qualify as an automatic baseline. Explicit input permits a specific version tag or SHA; an arbitrary SHA is a source comparison, not proof of publication. No rolling package names, external repository URLs or branch names. Duplicate/ambiguous versions, missing support or identical candidate/base commits stop the comparison. The resolver verifies selected tags against the canonical API; rate limiting or incomplete history means HOLD.
* Exact sources are exported from Git blobs without candidate checkout hooks. On **CPython 3.12.16**, both arms use the same SHA-256-locked Linux x64 dependency and build wheels. Their sdists, resulting wheels, package-file inventories, installed CLI and interpreter are checked in separate offline environments. **These are source-built wheels**, not PyPI wheel-to-wheel or native-release-lock comparisons. Both versions must satisfy this reviewed common dependency lock; update it deliberately if necessary. The candidate may have the same package version string as main's last release, so commit/tree/build hashes identify both arms.
* Standard public resources today are 4 vCPU, 16 GB RAM, 14 GB SSD ([GitHub specifications](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#standard-github-hosted-runners-for-public-repositories)). Work runs as an unprivileged non-runner service account under a network-isolated transient systemd unit, no credentials, visible 2-core cpuset/8 GiB hard memory limit, zero swap and process lifetime limits. CPU affinity separates the workload and observer on distinct guest-reported cores; this does **not** guarantee exclusive physical hardware. Both runtime arms are read-only during measurement. Record actual VM CPU, kernel, image, quotas/pressure, compiler artifacts and workload hashes. Standard images may change under the same OS label.
* Only the data-staging phase uses the network. Full uses **16 frozen real LibreNMS targets** and the matching recursive dependencies from `511b1b61a75a7b485be817f888434a9ac23a628b`; source archive, target paths, sizes and hashes live in `ci/inputs.lock.json`. No vendor MIB is copied into this repository. Smoke uses a byte-pinned generated synthetic MIB with 25 object types, a root and one notification; the format fixture contains 512 enum objects.
* Correctness comes first: both installed CLIs compile the tiny fixture in both modes. API results must have expected source/closure, status, actual warm or source-absent cache hits and expected OIDs. Compare module JSON, manifest and reconstructed OID index; the only artifact field normalized is the *verified* producer version. An expected product improvement that legitimately changes output is still **different work**, not a speedup. Retain the differing proof, document the change separately and do not silently select easier targets. This is **not** a 4,820-MIB conformance study.

## Timing protocol

`python-smi-native-release-pairs-v1` is a **new prospective comparison**. Its source corpus, panel names and full block counts match the earlier SMI cohort; fresh common-lock source builds, workflow/worker boundaries and results are not retroactive replacements for historical reports.

| Cell | Fixed full triplets |
| --- | ---: |
| Tiny offline permissive | 24 |
| Tiny offline strict; tiny source-present warm permissive | 12 each |
| Real16 offline permissive; real16 cold strict; real16 cold permissive | 12 each |
| Enum formatter strict (16 format calls per worker) | 12 |
| Real16 warm permissive; real16 offline strict | 6 each, descriptive only |

Total: **108** (96 primary + 12 descriptive). The synthetic smoke selects tiny offline and warm permissive, six triplets each, always descriptive. A0 and A1 are independent fresh processes using the baseline wheel; B uses the candidate. Each six consecutive triplets cover all six running orders. Both arms share fixture identities, modes, operation counts, toolchain, common dependencies and output validation. Each release/mode has its own immutable native cache template primed *outside* timed workers; each observation has an independent byte-verified copy. Cold compiles start empty. Non-native setup, copying, verification, and output validation are not charged to the native compile/format interval, but are included in process-level elapsed time. Peak RSS is the actual post-exec worker high-water value after native work (includes process setup), not a per-function allocation estimate.

Five idle probes plus an **active A/A control** precede any comparison. The active control runs 24 baseline children, with a fixed 512 native calls per child and a minimum native window of 250 ms. Per-child and per-block host checks remain active. Missing or noisy observations, cgroup CPU pressure above the 10% limit, steal above 2%, hardware drift within the run, unequal semantic output, or inadequate A/A controls do not become green by rerunning. Full timing is bounded to 65 minutes, with separate staging/qualification limits and a 105-minute outer job timeout (smoke: 32 minutes maximum). Smoke is intentionally shorter, not weaker release evidence.

Primary decisions use paired candidate/geometric-mean-baseline intervals plus A/A stability. The tolerance is a **5% throughput loss** (time ratio above 1/0.95), or **10% peak RSS growth**; a material regression, overlapping/inconclusive interval, or unqualified host is held. A descriptive or missing panel does not certify a release. Report all observed outcomes, including an early HOLD with zero candidate timings. Absolute milliseconds on different machines are not interchangeable; use ratios from the same job and compare like hardware/image cohorts.

## Outputs and limitations

The job summary and downloadable 30-day artifact contain status, immutable revisions, where available per-case correctness witnesses, raw CSV rows, host observations, summary JSON/Markdown and an event hash. Before measurement or on an interruption, only partial receipts may exist; the stage and exit code are retained when the workflow can record them. No credentials, worktrees, MIB source text, wheels or native caches are uploaded. Fork results are not trusted as release evidence. Use only maintainer-reviewed revisions; the sandbox limits reach and resources but is not proof of resistance to malicious benchmarks. Do not rerun to green or loosen thresholds after seeing a result. Existing Linux, Windows and macOS correctness CI is independent.

Local offline harness validation (no timing, no package install): `python3.12 -I -B -m unittest discover -s benchmarks/ci -p 'test_*.py'`. The actual benchmark launcher is restricted to its intended GitHub Actions event and isolated Linux capabilities.

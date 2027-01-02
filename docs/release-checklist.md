# Release Checklist

Follow this checklist for every release. Steps must be completed in order.

---

## 1. Pre-release verification

- [ ] All CI checks green on `main`: lint, type checking, security, and the full test matrix (Linux: Python 3.10–3.15; macOS and Windows: Python 3.12, 3.14, 3.15).
- [ ] Run the release gate script — it covers lint, format, mypy, tests, coverage, wheel
  build, duplicate check, and CLI smoke test in one step:
  ```bash
  .venv/bin/python scripts/run_release_gate.py
  ```
  All steps must show `[PASS]` and `Overall: PASSED`. Options:
  ```bash
  # keep the temporary wheel-test venv for inspection
  .venv/bin/python scripts/run_release_gate.py --keep-wheel-test-venv

  # emit a JSON report (useful for CI artifact upload)
  .venv/bin/python scripts/run_release_gate.py --json

  # smoke-test different MIBs
  .venv/bin/python scripts/run_release_gate.py --smoke-mibs IF-MIB IP-MIB SNMPv2-MIB
  ```
- [ ] No open issues tagged for this milestone that are not resolved
- [ ] If `~/test/mibs/` (or any local MIB corpus) is available, compile all of them:
  ```bash
  .venv/bin/trishul-smi compile --mib-dir ~/test/mibs -f json --cache-dir "" --verbose
  ```
  All known-valid fixtures must compile before tagging. For a mixed vendor corpus, compare
  strict and permissive results against the previous release: counts, expected error classes
  and source diagnostics, and expected permissive warnings and retained members. Malformed
  fixtures must meet their intended strict/permissive outcomes; investigate unexpected
  differences before tagging.
  Judge success by the CLI result rows, not by output file count: alias source files such as
  `*-V1SMI.my` can declare the same canonical module name and overwrite the same artifact path.
- [ ] When changing Python classifiers, inspect both wheel `METADATA` and sdist
  `PKG-INFO` for matching `Requires-Python`, version and classifier values.
  Install the built wheel into a clean environment for each new classifier;
  run `pip check`, both CLI version entry points, and an offline fixture compile.
- [ ] After changing the native cache layout, verify cold, warm and source-unavailable
  behavior in both modes, with default and explicit roots. Preserve legacy and other
  producer files. Use fresh output directories for upgrade checks; verify statuses
  and the expected numeric OIDs before pointing downstream tools at the new artifacts.
- [ ] Before attributing corpus or performance results to a new runtime revision,
  compare that exact candidate with the published release. Earlier frozen results
  describe only their recorded revisions.

---

## 2. Version bump

- [ ] Update `VERSION` in `trishul_smi/version.py` (Hatch is configured in `pyproject.toml` to read this file dynamically; do not add a static duplicate).
- [ ] Add a new section to `docs/CHANGELOG.md` following the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format:
  - Date in `YYYY-MM-DD`
  - `### Added` / `### Changed` / `### Fixed` / `### Removed` as applicable
  - `### Known Limitations` if any deferred issues remain
  - Add a reference link at the bottom: `[x.y.z]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/vx.y.z`
- [ ] Update `docs/architecture.md` `Last updated` date if the architecture changed
- [ ] Update `docs/roadmap.md` to mark shipped items as `done`

---

## 3. Final checks

- [ ] Re-run the release gate after the version bump to confirm the new version flows through
  correctly (wheel name, `trishul-smi version` output):
  ```bash
  uv pip install -e ".[dev]"   # or: .venv/bin/pip install -e ".[dev]"
  .venv/bin/python scripts/run_release_gate.py
  ```

---

## 4. Tag and publish

- [ ] Commit the version bump and changelog: `git commit -m "chore: release vx.y.z"`
- [ ] Tag the commit: `git tag vx.y.z`
- [ ] Push tag: `git push origin vx.y.z`
- [ ] Confirm the `release` GitHub Actions workflow completes successfully:
  - Test → Build → PyPI publish → GitHub Release created
- [ ] Confirm the `CI` workflow on the pushed commit is also green — **check every
  workflow triggered by the push, not just the release one** (`gh run list --limit 5`).
  The local gate and the release workflow run a single Python version, so a
  matrix-leg failure (e.g. a Python 3.13-only break) is invisible until this check
  (that exact gap shipped v0.4.9-v0.5.0 with a red `CI` run on every push).
- [ ] Verify the package is live: `pip install trishul-smi==x.y.z`

---

## 5. Post-release

- [ ] Close the milestone on GitHub (if used)
- [ ] Update any open issues that were resolved in this release
- [ ] Note any known limitations in the GitHub Release description if not already in the changelog

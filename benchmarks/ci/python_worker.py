"""One installed-package worker; native clock excludes fixture, validation and JSON proof work."""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import logging
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "inputs.lock.json").read_text())
# Remaining imported SNMP definitions are built-in base MIBs, not failed providers.
BASE = {
    "SNMPv2-SMI",
    "SNMPv2-TC",
    "SNMPv2-CONF",
    "SNMPv2-MIB",
    "SNMPv2-SMI-v1",
    "SNMPv2-TC-v1",
    "RFC1155-SMI",
    "RFC1213-MIB",
    "RFC-1212",
    "RFC-1215",
}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def canon(v):
    return hashlib.sha256(
        json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def file_sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cache_files(root):
    files = {}
    for path in sorted(root.rglob("*")):
        check(not path.is_symlink(), "unexpected linked cache entry")
        if path.is_dir():
            continue
        check(
            path.is_file() and path.suffix == ".json" and path.stat().st_size < 64 << 20,
            "unexpected native cache entry",
        )
        files[path.relative_to(root).as_posix()] = file_sha(path)
    return files


def peak():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("post-exec RSS unavailable")


def validate_bundle(out, names, version, permissive):
    rows = {}
    mods = {}
    indices = {}
    dup = set()
    graph = {}
    for p in sorted(out.iterdir()):
        check(
            not p.is_symlink()
            and p.is_file()
            and p.suffix == ".json"
            and p.stat().st_size <= 64 << 20,
            "invalid output file",
        )
        d = json.loads(p.read_bytes())
        check(
            d.pop("producer_version", None) == version
            and d.get("schema_version") == "1.1"
            and d.get("generated_by") == "trishul-smi"
            and d.get("generated_at") == "1970-01-01T00:00:00Z",
            "IR metadata mismatch",
        )
        rows[p.name] = canon(d)  # No normalization beyond the verified producer version.
        if p.name in {"manifest.json", "oid_index.json"}:
            continue
        name = d["module"]
        check(
            p.name == name + ".json" and (d.get("compile_mode") == "permissive") == permissive,
            "module header mismatch",
        )
        check(permissive or "warnings" not in d, "strict artifact contains warnings")
        mods[name] = len(d.get("warnings", []))
        graph[name] = d["imports"]
        for et in ("objects", "notifications"):
            for symbol, obj in d[et].items():
                oid = obj.get("oid")
                if oid is None:
                    continue
                check(oid == ".".join(map(str, obj["oid_path"])), "OID/path mismatch")
                ref = {
                    "module": name,
                    "object": symbol,
                    "class": obj["class"],
                    "object_type": obj["object_type"],
                }
                if obj["object_type"] == "OBJECT-TYPE":
                    ref["nodetype"] = obj.get("nodetype", "scalar")
                if oid in indices:
                    del indices[oid]
                    dup.add(oid)
                elif oid not in dup:
                    indices[oid] = ref
    manifest = json.loads((out / "manifest.json").read_bytes())
    index = json.loads((out / "oid_index.json").read_bytes())["oids"]
    check(
        bool(mods) and set(names) <= set(mods) and bool(indices) and index == indices,
        "empty/incorrect module or OID results",
    )
    check(
        manifest["sidecars"] == {"oid_index": "oid_index.json"}
        and len(manifest["modules"]) == len(mods)
        and {x["module"] for x in manifest["modules"]} == set(mods),
        "manifest coverage mismatch",
    )
    for m in manifest["modules"]:
        check(
            m["file"] == m["module"] + ".json"
            and (not permissive or m["warning_count"] == mods[m["module"]]),
            "manifest entry mismatch",
        )
    if names == ["BENCHSMALL000-MIB"]:
        n = names[0]
        obj = json.loads((out / (n + ".json")).read_bytes())
        check(
            set(obj["objects"]) == {"benchRoot"} | {f"benchObj{i}" for i in range(25)},
            "tiny fixture object loss",
        )
        check(
            set(obj["notifications"]) == {"benchNotify"} and len(index) == 27,
            "tiny fixture notification/index loss",
        )
        for i in range(25):
            check(
                index[f"1.3.6.1.4.1.55555.1.{i + 1}"]["object"] == f"benchObj{i}",
                "tiny fixture changed numeric OID",
            )
        check(
            index["1.3.6.1.4.1.55555.1.26"]["object"] == "benchNotify", "notification OID mismatch"
        )
    return rows, graph


def native_case(data, case, reps, version, timed=True, prime_root=None, prime_only=False):
    from trishul_smi import CompilerConfig, FileReader, MibCompiler

    group, state, mode = case.split("-")
    check(
        group in ("tiny", "real16")
        and state in ("cold", "offline", "warm")
        and mode in ("strict", "permissive"),
        "unknown compile benchmark",
    )
    perm = mode == "permissive"
    root = data / "fixtures/small" if group == "tiny" else data / "mibs"
    if group == "tiny":
        target = LOCK["tiny"]
        names = ["BENCHSMALL000-MIB"]
        target_files = {names[0]: target}
    else:
        target_files = {t["name"]: t for t in LOCK["corpus"]["targets"]}
        names = list(target_files)
        check(len(names) == 16, "real fixture count")
    dirs = [root] + sorted(
        (p for p in root.rglob("*") if p.is_dir()), key=lambda p: p.relative_to(root).as_posix()
    )
    cache = Path.cwd() / "cache"
    empty = Path.cwd() / "empty"
    empty.mkdir()
    known_sources = {}

    def compile_one(out, stage):
        cfg = CompilerConfig(
            output_dir=out,
            cache_dir=cache,
            cache_ttl_days=0,
            emit_manifest=True,
            emit_oid_index=True,
            reproducible=True,
            permissive=perm,
        )
        comp = MibCompiler(cfg)
        comp.add_reader(FileReader(*([empty] if stage == "offline" else dirs)))
        w = time.perf_counter_ns() if timed else 0
        c = time.process_time_ns() if timed else 0
        results = asyncio.run(comp.compile(*names))
        cpu = time.process_time_ns() - c if timed else 0
        wall = time.perf_counter_ns() - w if timed else 0
        status = "compiled" if stage == "cold" else "cached"
        observed_peak = peak() if timed else 0
        rows = {}
        for r in results:
            check(
                r.name not in rows
                and r.status == status
                and r.error is None
                and not r.missing_dependencies
                and bool(r.is_dependency) == (r.name not in names),
                "unexpected compile status/coverage",
            )
            check(
                [Path(x).name for x in r.output_paths] == [r.name + ".json"],
                "missing module output",
            )
            warnings = list(r.warnings)
            if stage == "offline":
                expected = "; source unavailable"
                matches = [
                    x for x in warnings if x.startswith("serving cached ") and x.endswith(expected)
                ]
                check(
                    len(matches) == 1 and r.source_path is None and r.name in known_sources,
                    "not an offline cache hit",
                )
                warnings.remove(matches[0])
            else:
                p = Path(r.source_path).resolve(strict=True)
                raw = p.read_bytes()
                try:
                    txt = raw.decode("utf-8")
                except UnicodeDecodeError:
                    txt = raw.decode("latin-1")
                source = {
                    "path": p.relative_to(root).as_posix(),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "text_sha256": hashlib.sha256(txt.encode()).hexdigest(),
                }
                if r.name in target_files:
                    t = target_files[r.name]
                    check(
                        source["path"] == t["path"] and source["sha256"] == t["sha256"],
                        "target source changed",
                    )
                if stage == "cold":
                    known_sources[r.name] = source
                else:
                    check(source == known_sources.get(r.name), "cache/source mismatch")
            rows[r.name] = {"warnings": warnings, "dependency": r.is_dependency}
        files, graph = validate_bundle(out, names, version, perm)
        check(set(graph) == set(rows) == set(known_sources), "compiled closure mismatch")
        aliases = {Path(o["path"]).stem for o in known_sources.values()}
        check(
            all(set(deps) <= set(rows) | aliases | BASE for deps in graph.values()),
            "unresolved import",
        )
        return (
            canon({"sources": known_sources, "rows": rows, "files": files}),
            cpu,
            wall,
            observed_peak,
        )

    def cache_snapshot():
        seen = set()
        result = {}
        for path in sorted(cache.rglob("*")):
            if path.is_dir() and not path.is_symlink():
                continue
            check(
                path.is_file()
                and not path.is_symlink()
                and path.suffix == ".json"
                and path.stat().st_size < 64 << 20,
                "unsupported native cache entry",
            )
            item = json.loads(path.read_bytes())
            declared = item["name"]
            check(
                declared in known_sources
                and item["source_fingerprint"]
                == known_sources[declared]["text_sha256"] + (":permissive" if perm else ""),
                "native cache/source fingerprint mismatch",
            )
            check(
                path.stem in {declared, Path(known_sources[declared]["path"]).stem},
                "wrong native cache key",
            )
            seen.add(declared)
            result[path.relative_to(cache).as_posix()] = file_sha(path)
        check(bool(result) and seen == set(known_sources), "incomplete native cache closure")
        return result

    prime = None
    if prime_only:
        check(state == "cold" and not timed, "invalid priming invocation")
        out = Path.cwd() / "initial-output"
        sem, _, _, _ = compile_one(out, "cold")
        witness = {
            "mode": mode,
            "version": version,
            "sources": known_sources,
            "semantic_sha256": sem,
            "cache_files": cache_snapshot(),
        }
        (Path.cwd() / "prime.json").write_text(json.dumps(witness, sort_keys=True))
        shutil.rmtree(out)
        return sem, len(names), 0, 0, 0
    if state != "cold":
        check(prime_root is not None, "missing arm-specific prime")
        template = prime_root / (group + "-" + mode)
        witness = json.loads((template / "prime.json").read_text())
        check(witness["mode"] == mode and witness["version"] == version, "wrong prime identity")
        known_sources.update(witness["sources"])
        prime = witness["semantic_sha256"]
        # No cold compilation in a warm/offline worker. A fresh private native
        # cache copied from this arm's mode-specific prime is verified twice.
        shutil.copytree(template / "cache", cache, symlinks=True)

        def verify_copy():
            files = cache_files(cache)
            check(files == witness["cache_files"], "native cache changed")

        verify_copy()
    cpu = wall = hwm = 0
    sem = None
    for _ in range(reps):
        if state == "cold" and cache.exists():
            shutil.rmtree(cache)
        out = Path.cwd() / "output"
        h, c, w, rss = compile_one(out, state)
        hwm = max(hwm, rss)
        check(
            (prime is None or h == prime) and (sem is None or h == sem),
            "written artifact/closure mismatch",
        )
        sem = h
        cpu += c
        wall += w
        shutil.rmtree(out)
    if state != "cold":
        verify_copy()
    return sem, len(names) * reps, cpu, wall, hwm


def formatter(data, reps, version, timed=True):
    from trishul_smi.output.json_fmt import JsonFormatter
    from trishul_smi.output.json_ir import make_json_artifact_metadata
    from trishul_smi.parser.smi_parser import SmiParser
    from trishul_smi.resolver.oid_resolver import resolve_oids

    f = data / "fixtures/enum" / LOCK["enum"]["path"]
    check(file_sha(f) == LOCK["enum"]["sha256"], "changed enum fixture")
    m = SmiParser().parse(f.read_text(), permissive=False)
    check(m.name == "ENUMBENCH-MIB" and not m.warnings, "enum setup failed")
    resolve_oids([m])
    fmt = JsonFormatter(
        no_texts=False,
        compact=False,
        permissive=False,
        modules_by_name={m.name: m},
        artifact_metadata=make_json_artifact_metadata(reproducible=True),
    )
    cpu = wall = 0
    calls = reps * 16 if timed else reps
    first = None
    for _ in range(calls):
        w = time.perf_counter_ns() if timed else 0
        c = time.process_time_ns() if timed else 0
        buffer = fmt.format(m)
        if timed:
            cpu += time.process_time_ns() - c
            wall += time.perf_counter_ns() - w
        if first is None:
            first = buffer
        else:
            check(first == buffer, "formatter output changed between calls")
    hwm = peak() if timed else 0
    obj = json.loads(first)
    check(
        obj.pop("producer_version") == version and canon(obj) == LOCK["enum_semantic_sha256"],
        "enum content/OID mismatch",
    )
    return LOCK["enum_semantic_sha256"], calls, cpu, wall, hwm


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--case", required=True)
    p.add_argument("--check-only", action="store_true")
    p.add_argument("--prime-only", action="store_true")
    p.add_argument("--prime-root", type=Path)
    p.add_argument("--reps", type=int, required=True)
    a = p.parse_args()
    check(1 <= a.reps <= 512, "unsupported repetition count")
    import trishul_smi

    check(
        Path(trishul_smi.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),
        "not installed runtime",
    )
    logging.disable(logging.CRITICAL)
    version = importlib.metadata.version("trishul-smi")
    if a.prime_only:
        check(
            a.check_only and a.reps == 1 and a.case != "enum-format-strict", "invalid prime request"
        )
    fn = (
        formatter(a.input.resolve(), a.reps, version, not a.check_only)
        if a.case == "enum-format-strict"
        else native_case(
            a.input.resolve(), a.case, a.reps, version, not a.check_only, a.prime_root, a.prime_only
        )
    )
    sem, units, c, w, hwm = fn
    if a.check_only:
        print(json.dumps({"case": a.case, "semantic_sha256": sem, "units": units}, sort_keys=True))
        return
    print(
        json.dumps(
            {
                "semantic_sha256": sem,
                "units": units,
                "reps": a.reps,
                "native_cpu_ns": c,
                "native_wall_ns": w,
                "peak_rss_bytes": hwm,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()

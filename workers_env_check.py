#!/usr/bin/env python3
"""Report selected Wrangler environment binding drift without touching Cloudflare."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import tomllib


TRACKED = {
    "d1_databases": "database_id",
    "kv_namespaces": "id",
    "r2_buckets": "bucket_name",
    "services": None,
    "durable_objects": None,
}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Binding:
    kind: str
    resource: str | None = None


def strip_jsonc(source: str) -> str:
    # Replace comments with whitespace without changing strings or line numbers.
    chars = list(source)
    i = 0
    while i < len(chars):
        if chars[i] == '"':
            i += 1
            while i < len(chars) and chars[i] != '"':
                i += 2 if chars[i] == '\\' else 1
            i += 1
        elif source.startswith("//", i) or source.startswith("/*", i):
            line = source.startswith("//", i)
            end = source.find("\n" if line else "*/", i + 2)
            if end == -1 and not line:
                raise ConfigError("unterminated JSONC comment")
            end = len(chars) if end == -1 else end + (0 if line else 2)
            chars[i:end] = [c if c in "\r\n" else " " for c in chars[i:end]]
            i = end
        else:
            i += 1

    # Remove only trailing commas outside strings, after comments were erased.
    i = 0
    while i < len(chars):
        if chars[i] == '"':
            i += 1
            while i < len(chars) and chars[i] != '"':
                i += 2 if chars[i] == '\\' else 1
        elif chars[i] == ",":
            j = i + 1
            while j < len(chars) and chars[j] in " \t\r\n":
                j += 1
            if j < len(chars) and chars[j] in "}]":
                chars[i] = " "
        i += 1
    return "".join(chars)


def unique_json_object(items: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in items:
        if key in result:
            raise ConfigError("duplicate JSON object key")
        result[key] = value
    return result


def load(path: Path) -> dict:
    try:
        source = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".toml":
            result = tomllib.loads(source)
        elif path.suffix.lower() in (".json", ".jsonc"):
            if path.suffix.lower() == ".jsonc":
                source = strip_jsonc(source)
            result = json.loads(source, object_pairs_hook=unique_json_object)
        else:
            raise ConfigError("use a .toml, .json or .jsonc file")
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        # Parser diagnostics may include private config content. Do not echo them.
        raise ConfigError("could not read or parse the config") from exc
    if not isinstance(result, dict):
        raise ConfigError("expected a config object")
    return result


def scope(config: dict, name: str) -> dict:
    if name == "@root":
        return config
    envs = config.get("env")
    if not isinstance(envs, dict) or not isinstance(envs.get(name), dict):
        raise ConfigError(f"unknown Wrangler environment {name!r}; use @root for top-level")
    return envs[name]


def bindings(config: dict, env_name: str) -> dict[str, Binding]:
    env = scope(config, env_name)
    result = {}

    def add(name: str, binding: Binding):
        if not isinstance(name, str) or not name:
            raise ConfigError(f"{env_name!r} contains a missing or invalid binding name")
        if name in result:
            raise ConfigError(f"{env_name!r} has a duplicate binding name {name!r}")
        result[name] = binding

    vars_ = env.get("vars", {})
    if not isinstance(vars_, dict):
        raise ConfigError(f"{env_name!r}: vars must be an object")
    for name in vars_:
        add(name, Binding("vars"))

    for kind, resource_key in TRACKED.items():
        rows = env.get(kind, {} if kind == "durable_objects" else [])
        if kind == "durable_objects":
            rows = rows.get("bindings", []) if isinstance(rows, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ConfigError(f"{env_name!r}: invalid {kind} shape")
        for row in rows:
            name = row.get("name" if kind == "durable_objects" else "binding")
            resource = row.get(resource_key) if resource_key else None
            if resource is not None and (not isinstance(resource, str) or not resource.strip()):
                raise ConfigError(f"{env_name!r}: invalid target for {kind}")
            add(name, Binding(kind, resource))
    return result


def compare(config: dict, reference: str, candidate: str, allow_shared=()) -> list[dict]:
    if reference == candidate:
        raise ConfigError("choose two different environments")
    left, right = bindings(config, reference), bindings(config, candidate)
    if not left and not right:
        raise ConfigError("neither environment contains a supported binding")
    shared = set(allow_shared)
    for name in sorted(shared):
        a, b = left.get(name), right.get(name)
        if not (a and a == b and a.resource and a.kind in TRACKED):
            raise ConfigError(f"--allow-shared {name!r} does not match a shared target")
    problems = []
    for name in sorted(left.keys() | right.keys()):
        a, b = left.get(name), right.get(name)
        if a is None:
            code, detail = "unexpected", f"only defined in {candidate!r} ({b.kind})"
        elif b is None:
            code, detail = "missing", f"not declared in {candidate!r} ({a.kind} in {reference!r})"
        elif a.kind != b.kind:
            code, detail = "kind-changed", f"{a.kind} in {reference!r}, {b.kind} in {candidate!r}"
        elif a.resource and a.resource == b.resource and name not in shared:
            code, detail = "shared-target", f"{a.kind} points at the same target in both environments"
        else:
            continue
        problems.append({"code": code, "binding": name, "detail": detail})
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("reference", help="e.g. production or @root")
    parser.add_argument("candidate", help="e.g. staging")
    parser.add_argument("--allow-shared", action="append", default=[], metavar="BINDING")
    parser.add_argument("--json", action="store_true", help="emit CI-friendly JSON")
    args = parser.parse_args(argv)
    try:
        findings = compare(load(args.config), args.reference, args.candidate, args.allow_shared)
    except ConfigError as exc:
        print(f"workers-env-check: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(findings, indent=2))
    elif findings:
        for finding in findings:
            print(f"{finding['code']}: {finding['binding']!r}: {finding['detail']}")
    else:
        print("No drift in supported bindings.")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())

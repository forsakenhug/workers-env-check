# Workers Env Check

**Catch staging pointing at your production database before you deploy.**

[![CI](https://github.com/forsakenhug/workers-env-check/actions/workflows/ci.yml/badge.svg)](https://github.com/forsakenhug/workers-env-check/actions/workflows/ci.yml)

Workers Env Check compares two environments in a Wrangler file. It runs locally with Python 3.11+, needs no Cloudflare token, and makes no network calls. It doesn't print resource IDs or variable values.

## Try the before / after

```sh
git clone https://github.com/forsakenhug/workers-env-check.git
cd workers-env-check
python workers_env_check.py example.wrangler.jsonc '@root' staging
```

```text
shared-target: 'DB': d1_databases points at the same target in both environments
missing: 'LOG_LEVEL': not declared in 'staging' (vars in '@root')
```

The intentionally broken fixture exits **1**. The fixed fixture exits **0**:

```sh
python workers_env_check.py examples/fixed.wrangler.jsonc '@root' staging
```

## Run it before deploy

Use `@root` for the top-level config, or pass two named environments. Add the command as a CI step before the deploy if those environments are meant to match:

```sh
python workers_env_check.py wrangler.toml production staging --json
```

You can also install this checkout in a virtual environment with `python -m pip install .` and run `workers-env-check` instead of `python workers_env_check.py`. No runtime dependencies.

- **0:** no findings in scope. **1:** drift found. **2:** invalid input or nothing supported to compare.
- **Intentional sharing:** pass `--allow-shared BINDING` once per deliberately shared binding. Unknown or stale exceptions fail rather than going unnoticed.
- **Tests:** `python -m unittest -v`.

## What it checks

- Missing, extra, or type-changed binding names for vars, D1, KV, R2, service bindings, and Durable Objects.
- The same explicit D1 ID, KV ID, or R2 bucket name under the **same binding name** in both environments.

This is a static check, not a full validator or a guarantee of isolation. It doesn't resolve different binding names that point to one resource, auto-provisioned targets, cross-account R2 names, runtime state, or secrets. It supports TOML, JSON and JSONC. See [Cloudflare's environment inheritance rules](https://developers.cloudflare.com/workers/wrangler/environments/#non-inheritable-keys-and-environments).

Found a false positive? A small **redacted** example and both environment names are enough to reproduce it. Don't post real config values, secrets, or resource IDs.

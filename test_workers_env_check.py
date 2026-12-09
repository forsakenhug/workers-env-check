import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workers_env_check import ConfigError, compare, load, main


class PreflightTests(unittest.TestCase):
    def test_missing_not_inherited_and_kind_drift(self):
        config = {
            "vars": {"LOG": "warn"},
            "d1_databases": [{"binding": "DATA", "database_id": "internal-production"}],
            "env": {"staging": {
                "kv_namespaces": [{"binding": "DATA", "id": "internal-staging"}],
                "services": [{"binding": "EXTRA", "service": "internal-workers"}],
            }},
        }
        self.assertEqual([(f["binding"], f["code"]) for f in compare(config, "@root", "staging")],
                         [("DATA", "kind-changed"), ("EXTRA", "unexpected"), ("LOG", "missing")])

    def test_shared_d1_kv_r2_and_explicit_exception(self):
        env = {
            "d1_databases": [{"binding": "DB", "database_id": "private-db"}],
            "kv_namespaces": [{"binding": "CACHE", "id": "private-kv"}],
            "r2_buckets": [{"binding": "ASSETS", "bucket_name": "private-bucket"}],
        }
        config = {**env, "env": {"staging": env}}
        facts = compare(config, "@root", "staging", ["ASSETS"])
        self.assertEqual([f["binding"] for f in facts], ["CACHE", "DB"])
        self.assertTrue(all(f["code"] == "shared-target" for f in facts))
        self.assertNotIn("private-", json.dumps(facts))
        with self.assertRaisesRegex(ConfigError, "does not match"):
            compare(config, "@root", "staging", ["WRONG"])

    def test_distinct_resources_and_secrets_not_in_report(self):
        config = {"env": {
            "prod": {"r2_buckets": [{"binding": "FILES", "bucket_name": "prod-files"}],
                     "secrets": {"required": ["PROD_SECRET"]}},
            "stage": {"r2_buckets": [{"binding": "FILES", "bucket_name": "stage-files"}]},
        }}
        self.assertEqual(compare(config, "prod", "stage"), [])

    def test_both_formats_and_cli_exit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonc = root / "wrangler.jsonc"
            jsonc.write_text(r'''{
              // The URL and escaped quote stay part of the string.
              "vars": { "SITE": "https://example.invalid/a\"/*b*/", },
              "env": { "stage": {/* empty */}, },
            }''', encoding="utf-8")
            self.assertEqual(load(jsonc)["vars"]["SITE"], 'https://example.invalid/a"/*b*/')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main([str(jsonc), "@root", "stage", "--json"]), 1)
            self.assertEqual(json.loads(out.getvalue())[0]["code"], "missing")
            toml = root / "wrangler.toml"
            toml.write_text('[[d1_databases]]\nbinding = "DB"\ndatabase_id = "a"\n'
                            '[[env.stage.d1_databases]]\nbinding = "DB"\ndatabase_id = "b"\n',
                            encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(toml), "@root", "stage"]), 0)

    def test_bad_input_does_not_echo_config(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrangler.json"
            path.write_text('{"secret-looking-value": "not closed }', encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main([str(path), "@root", "stage"]), 2)
            self.assertNotIn("secret-looking-value", err.getvalue())

    def test_rejects_duplicates_unknown_scope_and_empty_analysis(self):
        with self.assertRaisesRegex(ConfigError, "duplicate binding"):
            compare({"vars": {"DB": "var"}, "d1_databases": [{"binding": "DB"}],
                     "env": {"stage": {}}}, "@root", "stage")
        with self.assertRaisesRegex(ConfigError, "unknown"):
            compare({}, "@root", "does-not-exist")
        with self.assertRaisesRegex(ConfigError, "neither"):
            compare({"env": {"stage": {}}}, "@root", "stage")

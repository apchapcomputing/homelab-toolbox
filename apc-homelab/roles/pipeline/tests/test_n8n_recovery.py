"""Unit tests for n8n-recovery: the secrets scan, the sanitizer, retention and status.
No podman, no n8n. The real restore is exercised by tests/e2e_restore.sh (needs podman and images).

Run: python3 -m unittest discover -s apc-homelab/roles/pipeline/tests
"""

import datetime as dt
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "files" / "n8n_recovery.py"
spec = importlib.util.spec_from_file_location("n8n_recovery", SRC)
nr = importlib.util.module_from_spec(spec)
sys.modules["n8n_recovery"] = nr
spec.loader.exec_module(nr)

REPO_WORKFLOWS = HERE.parents[2] / "n8n-workflows"


def wf(**node):
    base = {"name": "N", "type": "n8n-nodes-base.httpRequest", "parameters": {}}
    base.update(node)
    return {"name": "W", "nodes": [base], "connections": {}}


class Scan(unittest.TestCase):
    def findings(self, workflow):
        return nr.scan(workflow)[0]

    def test_the_workflows_in_this_repo_are_clean(self):
        files = sorted(REPO_WORKFLOWS.glob("*.json"))
        self.assertGreaterEqual(len(files), 2)
        for f in files:
            for w in nr.load_workflows(f.read_text()):
                self.assertEqual(self.findings(w), [], f.name)

    def test_credentials_must_be_references(self):
        ok = wf(credentials={"httpHeaderAuth": {"id": "abc", "name": "Todoist API token"}})
        self.assertEqual(self.findings(ok), [])
        bad = wf(credentials={"httpHeaderAuth": {"id": "abc", "name": "x", "data": {"value": "s"}}})
        self.assertIn("must be only an id and a name", self.findings(bad)[0])

    def test_literal_tokens_are_found_by_what_they_look_like(self):
        samples = {
            "bearer": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123",
            "github": "ghp_" + "a" * 36,
            "github-pat": "github_pat_" + "A" * 40,
            "openai": "sk-" + "a" * 30,
            "slack": "xoxb-1234567890-abcdef",
            "aws": "AKIA" + "A" * 16,
            "telegram": "123456789:" + "a" * 35,
            "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
            "url": "https://user:hunter2pass@example.com/x",
            "key": "-----BEGIN OPENSSH PRIVATE KEY-----",
            "hex": "0123456789abcdef" * 4,        # an n8n encryption key, or a Todoist token
        }
        for name, value in samples.items():
            self.assertTrue(self.findings(wf(parameters={"jsCode": f"const x = '{value}';"})), name)

    def test_the_matched_value_is_never_printed(self):
        secret = "ghp_" + "Z" * 36
        out = "\n".join(self.findings(wf(parameters={"note": secret, "token": secret})))
        self.assertNotIn(secret, out)
        self.assertNotIn("ZZZZ", out)

    def test_headers_query_and_secret_named_fields(self):
        h = wf(parameters={"headerParameters": {"parameters": [{"name": "Authorization", "value": "Token 12345678"}]}})
        self.assertTrue(self.findings(h))
        q = wf(parameters={"queryParameters": {"parameters": [{"name": "api_key", "value": "12345678"}]}})
        self.assertTrue(self.findings(q))
        f = wf(parameters={"apiKey": "12345678abcd"})
        self.assertTrue(self.findings(f))

    def test_expressions_placeholders_and_ordinary_values_pass(self):
        fine = wf(parameters={
            "headerParameters": {"parameters": [{"name": "Authorization", "value": "={{ $json.token }}"}]},
            "queryParameters": {"parameters": [{"name": "project_id", "value": "6hv2jrpWj9QgvfR4"}]},
            "password": "={{ $env.X }}", "token": "REPLACE_WITH_YOUR_TOKEN",
            "url": "https://api.todoist.com/api/v1/tasks", "authentication": "genericCredentialType",
            "chatId": "REPLACE_WITH_YOUR_TELEGRAM_CHAT_ID", "sha": "0123456789abcdef"})
        self.assertEqual(self.findings(fine), [])

    def test_pinned_data_is_scanned_and_static_data_must_be_empty(self):
        w = wf()
        w["pinData"] = {"N": [{"json": {"auth": "Bearer " + "x" * 30}}]}
        self.assertTrue(self.findings(w))
        s = wf()
        s["staticData"] = {"global": {"last": 1}}
        self.assertIn("staticData", self.findings(s)[0])

    def test_webhook_without_authentication_is_a_warning_not_a_failure(self):
        w = wf(type="n8n-nodes-base.webhook", parameters={"path": "abc"})
        findings, warnings = nr.scan(w)
        self.assertEqual(findings, [])
        self.assertTrue(warnings)


class Normalize(unittest.TestCase):
    def test_drops_what_changes_by_itself_and_keeps_the_rest(self):
        w = {"id": "1", "name": "W", "active": True, "nodes": [], "connections": {}, "settings": {},
             "updatedAt": "t", "createdAt": "t", "versionId": "v", "staticData": {"x": 1},
             "meta": {"instanceId": "abc", "templateCredsSetupCompleted": True},
             "tags": [{"id": "1", "name": "ai", "createdAt": "t", "updatedAt": "t"}], "shared": [{}]}
        out = nr.normalize(w)
        self.assertEqual(sorted(out), ["active", "connections", "id", "meta", "name", "nodes", "settings", "tags"])
        self.assertEqual(out["meta"], {"templateCredsSetupCompleted": True})
        self.assertEqual(out["tags"], [{"id": "1", "name": "ai"}])

    def test_output_is_stable(self):
        a = nr.dumps({"b": 1, "a": {"d": 1, "c": 2}})
        b = nr.dumps({"a": {"c": 2, "d": 1}, "b": 1})
        self.assertEqual(a, b)
        self.assertTrue(a.endswith("\n"))

    def test_file_names(self):
        names = nr.file_names([{"id": "1", "name": "Todoist to inbox"}, {"id": "2", "name": "Alert on error!"},
                               {"id": "3", "name": "Twin"}, {"id": "4", "name": "Twin"}])
        self.assertEqual(sorted(names), ["alert-on-error.json", "todoist-to-inbox.json", "twin-3.json", "twin-4.json"])

    def test_load_rejects_things_that_are_not_workflows(self):
        with self.assertRaises(nr.Fail):
            nr.load_workflows('{"hello": 1}')


class Credentials(unittest.TestCase):
    def test_all_decrypted(self):
        n, types = nr.check_credentials(json.dumps([{"name": "a", "type": "t1", "data": {"v": "x"}},
                                                    {"name": "b", "type": "t2", "data": {"v": "y"}}]), 2)
        self.assertEqual((n, types), (2, ["t1", "t2"]))

    def test_empty_data_means_it_did_not_decrypt(self):
        with self.assertRaises(nr.Fail) as cm:
            nr.check_credentials(json.dumps([{"name": "a", "type": "t", "data": {}}]), 1)
        self.assertIn("a", str(cm.exception))

    def test_count_must_match_the_backup(self):
        with self.assertRaises(nr.Fail):
            nr.check_credentials(json.dumps([{"name": "a", "type": "t", "data": {"v": "x"}}]), 2)

    def test_values_are_not_in_the_error(self):
        try:
            nr.check_credentials(json.dumps([{"name": "a", "type": "t", "data": {"v": "TOPSECRET"}}]), 5)
        except nr.Fail as e:
            self.assertNotIn("TOPSECRET", str(e))


class Housekeeping(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (nr.BACKUP_DIR, nr.KEEP)
        nr.BACKUP_DIR = self.tmp
        self.addCleanup(lambda: (setattr(nr, "BACKUP_DIR", self.old[0]), setattr(nr, "KEEP", self.old[1])))

    def test_prune_keeps_the_newest(self):
        db = self.tmp / "db"
        db.mkdir()
        for i in range(1, 6):
            (db / f"n8n-2026010{i}-030000.dump").write_text("x")
            (db / f"n8n-2026010{i}-030000.dump.json").write_text("{}")
        nr.KEEP = 2
        nr.prune(db)
        self.assertEqual([p.name for p in sorted(db.glob("*.dump"))],
                         ["n8n-20260104-030000.dump", "n8n-20260105-030000.dump"])
        self.assertEqual(len(list(db.glob("*.json"))), 2)

    def test_key_fingerprint_does_not_reveal_the_key(self):
        fp = nr.key_fingerprint("a" * 64 + "\n")
        self.assertEqual(fp, nr.key_fingerprint("a" * 64))
        self.assertEqual(len(fp), 16)
        self.assertNotIn("a" * 8, fp)

    def write(self, name, ok=True, days=0, **extra):
        at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat(timespec="seconds")
        (self.tmp / name).write_text(json.dumps({"at": at, "ok": ok, **extra}))

    def status(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = nr.cmd_status(None)
        return code, buf.getvalue()

    def test_status_needs_a_recent_backup_and_a_passing_restore_test(self):
        code, out = self.status()
        self.assertEqual(code, 1)
        self.assertIn("no backup has run", out)
        self.assertIn("never been tested", out)
        self.write("last-backup.json")
        self.write("restore-test.json", workflows=2, credentials=2)
        self.assertEqual(self.status()[0], 0)

    def test_status_notices_a_failed_or_old_restore_test_and_a_stale_backup(self):
        self.write("last-backup.json", days=3)
        self.write("restore-test.json", ok=False, error="boom")
        code, out = self.status()
        self.assertEqual(code, 1)
        self.assertIn("3.0 days old", out)
        self.assertIn("restore test failed: boom", out)
        self.write("last-backup.json")
        self.write("restore-test.json", days=40)
        self.assertIn("40 days old", self.status()[1])


if __name__ == "__main__":
    unittest.main()

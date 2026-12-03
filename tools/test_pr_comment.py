"""Exercise the exact inline reporter without making live GitHub requests."""
import copy
from pathlib import Path
import re
import unittest

source = (Path(__file__).resolve().parents[1] / ".github/workflows/report-validation.yml").read_text()
source = re.search(r"<<'PY_REPORT'\n(.*?)\n          PY_REPORT", source, re.S)[1]
ns = {"__name__": "fixture"}
exec(compile("\n".join(line[10:] for line in source.splitlines()), "report-validation.yml", "exec"), ns)
report = ns["report"]
HEAD = "a" * 40
ROOT = {"full_name": "example/project"}
FORK = {"full_name": "viewer/project"}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.run = {"event": "pull_request", "status": "completed", "conclusion": "success",
                    "repository": ROOT, "head_repository": FORK, "id": 50, "workflow_id": 10,
                    "run_attempt": 2, "head_branch": "topic", "head_sha": HEAD,
                    "pull_requests": [{"number": 4, "head": {"sha": HEAD}}]}
        self.event = {"action": "completed", "repository": ROOT, "workflow_run": self.run}
        self.pr = {"number": 4, "state": "open", "head": {"ref": "topic", "repo": FORK, "sha": HEAD},
                   "base": {"repo": ROOT}}
        self.calls = []
        self.comments = []
        self.peers = []
        self.pr_matches = [self.pr]
        self.actual = copy.deepcopy(self.run)
        self.workflow_id = 10
        self.jobs = [{"conclusion": "success", "name": "@all <img>"},
                     {"conclusion": "skipped"}, {"conclusion": "failure"}]
        self.after_read = None

    def api(self, path, method="GET", body=None, **query):
        self.calls.append((path, method, body))
        if method != "GET":
            return {}
        if path == "/actions/workflows/ci.yml":
            return {"id": self.workflow_id}
        if path == "/pulls":
            self.assertEqual(query["head"], "viewer:topic")
            return self.pr_matches
        if path == "/pulls/4":
            return self.after_read or self.pr if len([c for c in self.calls if c[0] == path]) > 1 else self.pr
        if path == "/actions/runs/50":
            return self.actual
        if path == "/actions/workflows/10/runs":
            self.assertEqual(query["head_sha"], HEAD)
            return {"workflow_runs": self.peers}
        if path == "/actions/runs/50/attempts/2/jobs":
            return {"jobs": self.jobs}
        if path == "/issues/4/comments":
            return self.comments
        raise AssertionError(path)

    def call(self):
        return report(self.api, self.event, "ci.yml", "https://github.com")

    def writes(self):
        return [c for c in self.calls if c[1] != "GET"]

    def old_comment(self, run=49, attempt=1, user="github-actions[bot]"):
        return {"id": 12, "user": {"login": user, "type": "Bot" if user.endswith("[bot]") else "User"},
                "body": f"<!-- shared-ci-report:10 -->\n<!-- shared-ci-source:{run}/{attempt} -->\nold"}

    def test_creates_safe_summary(self):
        self.call()
        ((path, method, data),) = self.writes()
        self.assertEqual((path, method), ("/issues/4/comments", "POST"))
        self.assertIn("通过", data["body"])
        self.assertIn("跳过 1", data["body"])
        self.assertNotIn("@all", data["body"])
        self.assertIn("/actions/runs/50/attempts/2", data["body"])

    def test_updates_same_bot_comment_on_failure(self):
        self.comments = [self.old_comment()]
        self.actual["conclusion"] = self.run["conclusion"] = "failure"
        self.call()
        ((path, method, data),) = self.writes()
        self.assertEqual((path, method), ("/issues/comments/12", "PATCH"))
        self.assertIn("❌ 失败", data["body"])

    def test_ignores_non_ci_and_workflow_mismatch(self):
        self.run["event"] = "push"
        self.call()
        self.assertEqual(self.calls, [])
        self.run["event"] = "pull_request"
        self.workflow_id = 11
        self.call()
        self.assertFalse(self.writes())

    def test_fork_missing_association_uses_unique_head(self):
        self.run["pull_requests"] = []
        self.call()
        self.assertEqual(self.writes()[0][1], "POST")

    def test_ambiguous_fork_does_not_post(self):
        self.run["pull_requests"] = []
        self.pr_matches.append({**self.pr, "number": 5})
        self.call()
        self.assertFalse(self.writes())

    def test_closed_or_outdated_pr_does_not_post(self):
        self.pr["state"] = "closed"
        self.call()
        self.pr["state"] = "open"
        self.pr["head"]["sha"] = "b" * 40
        self.call()
        self.assertFalse(self.writes())

    def test_changed_head_just_before_write_does_not_post(self):
        self.after_read = copy.deepcopy(self.pr)
        self.after_read["head"]["sha"] = "b" * 40
        self.call()
        self.assertFalse(self.writes())

    def test_outdated_run_or_attempt_does_not_post(self):
        self.actual["run_attempt"] = 3
        self.call()
        self.actual["run_attempt"] = 2
        self.peers = [{**self.run, "id": 51, "status": "queued"}]
        self.call()
        self.assertFalse(self.writes())

    def test_existing_newer_summary_does_not_post(self):
        self.comments = [self.old_comment(run=51)]
        self.call()
        self.assertFalse(self.writes())

    def test_does_not_edit_spoofed_comment(self):
        self.comments = [self.old_comment(user="contributor")]
        self.call()
        self.assertEqual(self.writes()[0][1], "POST")

    def test_idempotent_if_body_already_current(self):
        self.call()
        self.comments = [{**self.old_comment(run=50, attempt=2), "body": self.writes()[0][2]["body"]}]
        self.calls.clear()
        self.call()
        self.assertFalse(self.writes())

    def test_snapshot_from_different_commit_is_ignored(self):
        self.pr["head"]["sha"] = "b" * 40
        self.run["pull_requests"][0]["head"]["sha"] = "b" * 40
        self.call()
        self.assertFalse(self.writes())


if __name__ == "__main__":
    unittest.main()

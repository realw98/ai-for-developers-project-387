import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from opencode_github import (
    apply_labels,
    complete_triage,
    configured_model,
    gh,
    parse_command,
    route_event,
)


class ParseCommandTests(unittest.TestCase):
    def test_ci_default_agent_is_read_only_ask(self):
        repository_root = Path(__file__).resolve().parents[2]
        config = json.loads(
            (repository_root / ".github" / "opencode-ci.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(config["default_agent"], "ask")

    def test_implementation_modes_use_their_configured_model(self):
        repository_root = Path(__file__).resolve().parents[2]
        config_path = repository_root / ".github" / "opencode-ci.json"
        global_model = json.loads(config_path.read_text(encoding="utf-8"))["model"]

        self.assertEqual(
            configured_model("implement", config_path),
            "opencode/glm-5.3",
        )
        self.assertEqual(
            configured_model("implement-spec", config_path),
            "opencode/glm-5.3",
        )
        self.assertEqual(configured_model("ask", config_path), global_model)

    def test_full_agent_is_told_to_use_publish_token_for_publication(self):
        repository_root = Path(__file__).resolve().parents[2]
        config = json.loads(
            (repository_root / ".github" / "opencode-ci.json").read_text(
                encoding="utf-8"
            )
        )
        instructions = config["agents"]["full"]["system"]

        self.assertIn("OPENCODE_PUBLISH_TOKEN", instructions)
        self.assertIn("GH_TOKEN", instructions)
        self.assertIn("git push", instructions)
        self.assertIn("gh pr create", instructions)

    def test_alias_and_mode_are_parsed(self):
        parsed = parse_command("/oc implement fix booking\nAlso add a regression test")

        self.assertEqual(parsed["mode"], "implement")
        self.assertEqual(parsed["prompt"], "fix booking\nAlso add a regression test")

    def test_implement_spec_is_not_implement_prefix(self):
        parsed = parse_command("/opencode implement-spec #12")

        self.assertEqual(parsed["mode"], "implement-spec")
        self.assertEqual(parsed["prompt"], "#12")

    def test_no_mode_uses_ask_agent(self):
        parsed = parse_command("/oc\nExplain the booking flow")

        self.assertEqual(parsed["mode"], "ask")
        self.assertEqual(parsed["prompt"], "Explain the booking flow")

    def test_full_mode_must_be_explicit(self):
        parsed = parse_command("/opencode full create a PR")

        self.assertEqual(parsed["mode"], "full")
        self.assertEqual(parsed["prompt"], "create a PR")

    def test_unknown_first_word_remains_an_ask_prompt(self):
        parsed = parse_command("/oc explain the booking flow")

        self.assertEqual(parsed["mode"], "ask")
        self.assertEqual(parsed["prompt"], "explain the booking flow")

    def test_empty_command_requests_help(self):
        self.assertEqual(parse_command("/opencode"), {"mode": "help", "prompt": ""})

    def test_context_modes_run_without_a_request(self):
        for mode in ("triage", "implement", "implement-spec", "review"):
            parsed = parse_command(f"/oc {mode}")

            self.assertEqual(parsed, {"mode": mode, "prompt": ""})

    def test_ask_and_full_still_need_a_request(self):
        self.assertEqual(parse_command("/oc ask"), {"mode": "help", "prompt": ""})
        self.assertEqual(parse_command("/oc full"), {"mode": "help", "prompt": ""})

    def test_triage_confirmation_requires_allowed_pair(self):
        parsed = parse_command("/oc triage apply bug needs-info")

        self.assertEqual(parsed["mode"], "triage-apply")
        self.assertEqual(parsed["category"], "bug")
        self.assertEqual(parsed["state"], "needs-info")
        self.assertEqual(parse_command("/oc triage apply arbitrary needs-info")["mode"], "help")

    def test_non_command_comment_is_ignored(self):
        self.assertIsNone(parse_command("Please use /oc review on this later"))


class RouteEventTests(unittest.TestCase):
    def event(self, body, *, is_pr=False, login="realw98", user_type="User"):
        issue = {"number": 7}
        if is_pr:
            issue["pull_request"] = {"url": "https://api.github.com/repos/a/b/pulls/7"}
        return {
            "action": "created",
            "repository": {"owner": {"login": "realw98"}},
            "comment": {"body": body, "user": {"login": login, "type": user_type}},
            "issue": issue,
        }

    def test_only_repository_owner_can_invoke(self):
        route = route_event(
            "issue_comment",
            self.event("/oc ask explain this", login="external"),
            "realw98",
        )
        self.assertEqual(route["mode"], "ignore")

    def test_pr_allows_read_only_triage_and_review_modes(self):
        for mode in ("ask", "triage", "review"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode} inspect this", is_pr=True),
                "realw98",
            )
            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["target"], "pull_request")

    def test_pr_blocks_mutating_modes_and_explicit_full_agent(self):
        for command in (
            "/oc implement fix this",
            "/oc implement-spec #3",
            "/oc full make a code change",
        ):
            route = route_event(
                "issue_comment",
                self.event(command, is_pr=True),
                "realw98",
            )
            self.assertEqual(route["mode"], "blocked")

    def test_argument_free_review_runs_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc review", is_pr=True),
            "realw98",
        )

        self.assertEqual(route["mode"], "review")
        self.assertEqual(route["target"], "pull_request")
        self.assertEqual(route["prompt"], "")

    def test_argument_free_triage_runs_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc triage", is_pr=True),
            "realw98",
        )

        self.assertEqual(route["mode"], "triage")
        self.assertEqual(route["target"], "pull_request")
        self.assertEqual(route["prompt"], "")

    def test_argument_free_review_requests_help_on_issue(self):
        route = route_event(
            "issue_comment",
            self.event("/oc review"),
            "realw98",
        )

        self.assertEqual(route["mode"], "help")
        self.assertIn("PR", route["message"])

    def test_argument_free_triage_and_implement_run_on_issue(self):
        for mode in ("triage", "implement", "implement-spec"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode}"),
                "realw98",
            )

            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["prompt"], "")

    def test_argument_free_implement_modes_stay_blocked_on_pr(self):
        for command in ("/oc implement", "/oc implement-spec"):
            route = route_event(
                "issue_comment",
                self.event(command, is_pr=True),
                "realw98",
            )

            self.assertEqual(route["mode"], "blocked")

    def test_issue_opened_and_reopened_start_auto_triage(self):
        for action in ("opened", "reopened"):
            route = route_event(
                "issues",
                {"action": action, "issue": {"number": 42}},
                "realw98",
            )
            self.assertEqual(route["mode"], "auto-triage")
            self.assertEqual(route["number"], 42)

    def test_opened_issue_with_existing_state_label_is_left_untouched(self):
        route = route_event(
            "issues",
            {
                "action": "opened",
                "issue": {
                    "number": 42,
                    "labels": [{"name": "ready-for-agent"}],
                },
            },
            "realw98",
        )

        self.assertEqual(route["mode"], "ignore")

    def test_reopened_issue_with_state_label_starts_auto_triage(self):
        route = route_event(
            "issues",
            {
                "action": "reopened",
                "issue": {
                    "number": 42,
                    "labels": [{"name": "needs-triage"}],
                },
            },
            "realw98",
        )

        self.assertEqual(route["mode"], "auto-triage")
        self.assertEqual(route["action"], "reopened")


class TriageCompletionTests(unittest.TestCase):
    def test_reopened_issue_replaces_role_labels_and_preserves_others(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text(
                json.dumps(
                    {
                        "category": "enhancement",
                        "state": "wontfix",
                        "comment": "",
                    }
                ),
                encoding="utf-8",
            )
            route_data = {
                "mode": "auto-triage",
                "target": "issue",
                "number": 42,
                "action": "reopened",
            }

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(result_path),
                    },
                ),
                patch(
                    "opencode_github.current_labels",
                    return_value={"bug", "needs-triage", "custom-label"},
                ),
                patch("opencode_github.apply_labels") as apply,
                patch("opencode_github.post_body") as post,
            ):
                complete_triage()

        apply.assert_called_once_with(
            "issue", 42, "enhancement", "wontfix"
        )
        post.assert_not_called()

    @patch("opencode_github.current_labels")
    @patch("opencode_github.gh")
    def test_apply_labels_preserves_unrelated_labels(self, gh, current_labels):
        current_labels.return_value = {"bug", "needs-info", "custom-label"}

        apply_labels("issue", 42, "enhancement", "ready-for-agent")

        gh.assert_called_once_with(
            [
                "issue",
                "edit",
                "42",
                "--remove-label",
                "bug",
                "--remove-label",
                "needs-info",
                "--add-label",
                "enhancement",
                "--add-label",
                "ready-for-agent",
            ]
        )


class GitHubCommandTests(unittest.TestCase):
    @patch.dict(
        os.environ,
        {
            "GITHUB_REPOSITORY": "owner/repo",
            "GH_TOKEN": "publish-token",
            "GITHUB_TOKEN": "actions-token",
        },
        clear=True,
    )
    @patch("opencode_github.subprocess.run")
    def test_gh_can_select_actions_token_for_adapter_comments(self, run):
        gh(["issue", "comment", "7"], token_env="GITHUB_TOKEN")

        self.assertEqual(run.call_args.args[0][:3], ["gh", "issue", "comment"])
        self.assertEqual(run.call_args.kwargs["env"]["GH_TOKEN"], "actions-token")

    @patch.dict(
        os.environ,
        {
            "GITHUB_REPOSITORY": "owner/repo",
            "GH_TOKEN": "publish-token",
        },
        clear=True,
    )
    @patch("opencode_github.subprocess.run")
    def test_gh_rejects_missing_explicit_token(self, run):
        with self.assertRaisesRegex(RuntimeError, "GITHUB_TOKEN is empty"):
            gh(["issue", "comment", "7"], token_env="GITHUB_TOKEN")

        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

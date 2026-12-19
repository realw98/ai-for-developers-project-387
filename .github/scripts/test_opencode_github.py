import json
import os
import re
import subprocess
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
    post_body,
    post_triage_failure,
    prepare_branch,
    publish_implementation,
    report_execution_failure,
    route_event,
    write_context,
)
from opencode_github import main as main_command
from opencode_github import route as route_command


def fake_completed(returncode=0, stdout=""):
    """Build a minimal stand-in for a finished subprocess.run result."""
    return type(
        "Result",
        (),
        {"returncode": returncode, "stdout": stdout, "stderr": ""},
    )()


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
        self.assertIn("workflow posts your final response", instructions)
        self.assertIn("do not post comments yourself", instructions)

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

    def test_non_command_comment_is_ignored(self):
        self.assertIsNone(parse_command("Please use /oc review on this later"))

    def test_command_must_start_at_first_character(self):
        self.assertIsNone(parse_command("  /oc ask Explain the booking flow"))


class BudgetAdmissionTests(unittest.TestCase):
    repository_owner = "repository-owner"

    def run_budget_check(
        self,
        runs,
        *,
        event=None,
        event_name="issue_comment",
        run_id="900",
        run_attempt="1",
        api_error=None,
        attempt_error=None,
        attempt_details=None,
        total_count=None,
        workflow_runs=None,
    ):
        attempt_details = attempt_details or {}
        workflow_runs = workflow_runs or {"opencode.yml": runs}
        if event is None:
            event = {
                "issue": {
                    "number": 7,
                    "pull_request": {"url": "https://api.github.com/repos/a/b/pulls/7"},
                },
                "comment": {
                    "id": 701,
                    "body": "/oc ask Explain the booking flow",
                    "user": {"login": self.repository_owner, "type": "User"},
                },
            }
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "github-output"

            def github_response(args, **_kwargs):
                if api_error is not None:
                    raise api_error
                if args[:2] == ["api", "--paginate"]:
                    workflow_name = (
                        args[-1].split("/workflows/", maxsplit=1)[1]
                        .split("/runs", maxsplit=1)[0]
                    )
                    workflow_history = workflow_runs.get(workflow_name, [])
                    response_body = json.dumps(
                        [
                            {
                                "total_count": (
                                    total_count
                                    if workflow_name == "opencode.yml"
                                    and total_count is not None
                                    else len(workflow_history)
                                ),
                                "workflow_runs": workflow_history,
                            }
                        ]
                    )
                elif args[0] == "api" and "/attempts/" in args[1]:
                    if attempt_error is not None:
                        raise attempt_error
                    run_path, attempt_text = args[1].rsplit("/attempts/", maxsplit=1)
                    run_id_text = run_path.rsplit("/", maxsplit=1)[1]
                    attempt_number = int(attempt_text)
                    details = attempt_details.get(
                        (run_id_text, attempt_number),
                        {
                            "id": int(run_id_text),
                            "run_attempt": attempt_number,
                            "run_started_at": (
                                f"2026-01-01T00:00:{attempt_number:02d}Z"
                            ),
                        },
                    )
                    response_body = json.dumps(details)
                else:
                    self.fail(f"Unexpected gh call: {args}")
                return subprocess.CompletedProcess(
                    args=["gh", *args],
                    returncode=0,
                    stdout=response_body,
                    stderr="",
                )

            with (
                patch.dict(
                    os.environ,
                    {
                        "GITHUB_EVENT_NAME": event_name,
                        "GITHUB_REPOSITORY": "repository-owner/repository",
                        "GITHUB_RUN_ID": run_id,
                        "GITHUB_RUN_ATTEMPT": run_attempt,
                        "GITHUB_OUTPUT": str(output_path),
                    },
                ),
                patch("opencode_github.read_event", return_value=event),
                patch("opencode_github.gh", side_effect=github_response) as github,
                patch("sys.argv", ["opencode_github.py", "budget-check"]),
            ):
                main_command()

            return dict(
                line.split("=", maxsplit=1)
                for line in output_path.read_text(encoding="utf-8").splitlines()
            ), github

    def test_budget_allows_the_fifth_matching_action_attempt(self):
        marker = "oc-budget-v1:pr:7:comment:"
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": f"{marker}701",
                "event": "issue_comment",
                "conclusion": None,
            },
            {
                "id": 899,
                "run_attempt": 4,
                "display_title": f"{marker}700",
                "event": "issue_comment",
                "conclusion": "failure",
            },
        ]

        outputs, github = self.run_budget_check(runs)

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["reason"], "")
        self.assertEqual(outputs["attempts"], "5")
        self.assertEqual(outputs["last_allowed_run_id"], "900")
        self.assertEqual(outputs["last_allowed_attempt"], "1")
        self.assertEqual(github.call_count, 2)

    def test_auto_review_attempts_share_the_manual_pr_budget(self):
        head_sha = "a" * 40
        event = {
            "action": "opened",
            "repository": {
                "full_name": "repository-owner/repository",
                "owner": {"login": self.repository_owner},
            },
            "pull_request": {
                "number": 7,
                "draft": False,
                "head": {
                    "sha": head_sha,
                    "repo": {"full_name": "repository-owner/repository"},
                },
                "base": {"sha": "b" * 40},
            },
        }
        workflow_runs = {
            "opencode.yml": [
                {
                    "id": 899,
                    "run_attempt": 3,
                    "display_title": "oc-budget-v1:pr:7:comment:701",
                    "event": "issue_comment",
                    "run_started_at": "2026-01-01T00:00:00Z",
                }
            ],
            "auto-review.yml": [
                {
                    "id": 900,
                    "run_attempt": 2,
                    "display_title": f"oc-budget-v1:pr:7:auto:{head_sha}",
                    "event": "pull_request",
                    "run_started_at": "2026-01-02T00:00:00Z",
                }
            ],
        }

        outputs, _github = self.run_budget_check(
            [],
            event=event,
            event_name="pull_request",
            run_attempt="2",
            workflow_runs=workflow_runs,
        )

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["attempts"], "5")

    def test_invalid_automatic_pr_event_does_not_enter_the_budget(self):
        event = {
            "action": "opened",
            "repository": {
                "full_name": "repository-owner/repository",
                "owner": {"login": self.repository_owner},
            },
            "pull_request": {
                "number": 7,
                "draft": False,
                "head": {
                    "sha": "a" * 40,
                    "repo": {"full_name": "repository-owner/repository"},
                },
                "base": {"sha": "invalid"},
            },
        }

        outputs, _github = self.run_budget_check(
            [],
            event=event,
            event_name="pull_request",
        )

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["attempts"], "0")

    def test_budget_denies_the_sixth_matching_action_attempt(self):
        marker = "oc-budget-v1:pr:7:comment:"
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": f"{marker}701",
                "event": "issue_comment",
                "created_at": "2026-01-02T00:00:00Z",
                "run_started_at": "2026-01-02T00:00:06Z",
            },
            {
                "id": 899,
                "run_attempt": 5,
                "display_title": f"{marker}700",
                "event": "issue_comment",
                "created_at": "2026-01-01T00:00:00Z",
                "run_started_at": "2026-01-01T00:00:05Z",
                "conclusion": "cancelled",
            },
        ]

        outputs, _github = self.run_budget_check(runs)

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "limit_exhausted")
        self.assertEqual(outputs["attempts"], "6")
        self.assertEqual(outputs["last_allowed_run_id"], "899")
        self.assertEqual(outputs["last_allowed_attempt"], "5")

    def test_budget_is_scoped_to_pr_and_marker(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
            },
            {
                "id": 899,
                "run_attempt": 5,
                "display_title": "oc-budget-v1:pr:17:comment:700",
                "event": "issue_comment",
            },
            {
                "id": 898,
                "run_attempt": 5,
                "display_title": "OpenCode (outside PR budget)",
                "event": "issue_comment",
            },
        ]

        outputs, _github = self.run_budget_check(runs)

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["attempts"], "1")

    def test_issue_agent_runs_do_not_consume_a_pr_budget(self):
        event = {
            "issue": {"number": 7},
            "comment": {
                "id": 701,
                "body": "/oc ask Explain the booking flow",
                "user": {"login": self.repository_owner, "type": "User"},
            },
        }

        outputs, github = self.run_budget_check(
            [], event=event, event_name="issue_comment"
        )

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["attempts"], "0")
        github.assert_not_called()

    def test_non_owner_and_non_prefix_comments_do_not_query_actions_history(self):
        comment_events = [
            {
                "body": "/oc ask Explain the booking flow",
                "user": {"login": "another-user", "type": "User"},
            },
            {
                "body": "Please use /oc ask on this",
                "user": {
                    "login": self.repository_owner,
                    "type": "User",
                },
            },
            {
                "body": "/oc ask Explain the booking flow",
                "user": {
                    "login": self.repository_owner,
                    "type": "Bot",
                },
            },
        ]

        for comment in comment_events:
            with self.subTest(comment=comment):
                event = {
                    "issue": {
                        "number": 7,
                        "pull_request": {
                            "url": "https://api.github.com/repos/a/b/pulls/7"
                        },
                    },
                    "comment": {"id": 701, **comment},
                }

                outputs, github = self.run_budget_check([], event=event)

                self.assertEqual(outputs["allowed"], "true")
                self.assertEqual(outputs["attempts"], "0")
                github.assert_not_called()

    def test_budget_fails_closed_when_current_attempt_is_missing(self):
        runs = [
            {
                "id": 899,
                "run_attempt": 1,
                "display_title": "oc-budget-v1:pr:7:comment:700",
                "event": "issue_comment",
            }
        ]

        outputs, _github = self.run_budget_check(runs)

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "")

    def test_budget_fails_closed_when_history_is_incomplete(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
            }
        ]

        outputs, _github = self.run_budget_check(runs, total_count=2)

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "")

    def test_budget_fails_closed_when_actions_history_cannot_be_read(self):
        outputs, _github = self.run_budget_check(
            [],
            api_error=subprocess.CalledProcessError(returncode=1, cmd=["gh", "api"]),
        )

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "")

    def test_budget_counts_each_rerun_attempt(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 2,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
            },
            {
                "id": 899,
                "run_attempt": 3,
                "display_title": "oc-budget-v1:pr:7:comment:700",
                "event": "issue_comment",
            },
        ]

        outputs, _github = self.run_budget_check(runs, run_attempt="2")

        self.assertEqual(outputs["allowed"], "true")
        self.assertEqual(outputs["attempts"], "5")

    def test_last_allowed_log_link_tracks_interleaved_reruns(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 3,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
                "created_at": "2026-01-01T00:00:01Z",
                "run_started_at": "2026-01-01T00:00:05Z",
            },
            {
                "id": 899,
                "run_attempt": 3,
                "display_title": "oc-budget-v1:pr:7:comment:700",
                "event": "issue_comment",
                "created_at": "2026-01-01T00:00:00Z",
                "run_started_at": "2026-01-01T00:00:04Z",
            },
        ]
        attempt_details = {
            ("899", 1): {
                "id": 899,
                "run_attempt": 1,
                "run_started_at": "2026-01-01T00:00:00Z",
            },
            ("899", 2): {
                "id": 899,
                "run_attempt": 2,
                "run_started_at": "2026-01-01T00:00:02Z",
            },
            ("900", 2): {
                "id": 900,
                "run_attempt": 2,
                "run_started_at": "2026-01-01T00:00:03Z",
            },
            ("900", 1): {
                "id": 900,
                "run_attempt": 1,
                "run_started_at": "2026-01-01T00:00:01Z",
            },
        }

        outputs, _github = self.run_budget_check(
            runs,
            run_attempt="3",
            attempt_details=attempt_details,
        )

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["attempts"], "6")
        self.assertEqual(outputs["last_allowed_run_id"], "899")
        self.assertEqual(outputs["last_allowed_attempt"], "3")

    def test_missing_last_attempt_metadata_fails_closed(self):
        runs = [
            {
                "id": run_id,
                "run_attempt": 1,
                "display_title": (
                    "oc-budget-v1:pr:7:comment:701"
                    if run_id == 900
                    else f"oc-budget-v1:pr:7:comment:{run_id}"
                ),
                "event": "issue_comment",
            }
            for run_id in range(895, 901)
        ]

        outputs, _github = self.run_budget_check(
            runs,
            attempt_error=subprocess.CalledProcessError(
                returncode=1, cmd=["gh", "api"]
            ),
        )

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "6")
        self.assertEqual(outputs["last_allowed_run_id"], "")
        self.assertEqual(outputs["last_allowed_attempt"], "")

    def test_attempt_detail_api_failure_fails_closed_instead_of_wrong_link(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
                "created_at": "2026-01-02T00:00:00Z",
                "run_started_at": "2026-01-02T00:00:06Z",
            },
            {
                "id": 899,
                "run_attempt": 5,
                "display_title": "oc-budget-v1:pr:7:comment:700",
                "event": "issue_comment",
                "created_at": "2026-01-01T00:00:00Z",
                "run_started_at": "2026-01-01T00:00:05Z",
            },
        ]

        outputs, _github = self.run_budget_check(
            runs,
            attempt_error=subprocess.CalledProcessError(
                returncode=1, cmd=["gh", "api"]
            ),
        )

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "6")
        self.assertEqual(outputs["last_allowed_run_id"], "")
        self.assertEqual(outputs["last_allowed_attempt"], "")

    def test_attempt_detail_requires_attempt_specific_start_time(self):
        runs = [
            {
                "id": 900,
                "run_attempt": 1,
                "display_title": "oc-budget-v1:pr:7:comment:701",
                "event": "issue_comment",
                "run_started_at": "2026-01-02T00:00:06Z",
            },
            {
                "id": 899,
                "run_attempt": 5,
                "display_title": "oc-budget-v1:pr:7:comment:700",
                "event": "issue_comment",
                "run_started_at": "2026-01-01T00:00:05Z",
            },
        ]
        attempt_details = {
            ("899", attempt): {
                "id": 899,
                "run_attempt": attempt,
                "created_at": f"2026-01-01T00:00:0{attempt}Z",
            }
            for attempt in range(1, 5)
        }

        outputs, _github = self.run_budget_check(
            runs,
            attempt_details=attempt_details,
        )

        self.assertEqual(outputs["allowed"], "false")
        self.assertEqual(outputs["reason"], "budget_check_failed")
        self.assertEqual(outputs["attempts"], "6")


class BudgetReportTests(unittest.TestCase):
    def test_exhaustion_report_includes_head_sha_and_both_attempt_logs(self):
        event = {
            "issue": {
                "number": 7,
                "pull_request": {"url": "https://api.github.com/repos/a/b/pulls/7"},
            },
            "comment": {
                "id": 701,
                "body": "/oc ask Explain the booking flow",
                "user": {"login": "repository-owner", "type": "User"},
            },
        }
        calls = []

        def gh_response(args, **_kwargs):
            calls.append(args)
            if args[:2] == ["pr", "view"]:
                return subprocess.CompletedProcess(
                    args=["gh", *args],
                    returncode=0,
                    stdout="current-head-sha\n",
                    stderr="",
                )
            if args[:2] == ["pr", "comment"]:
                return subprocess.CompletedProcess(
                    args=["gh", *args], returncode=0, stdout="", stderr=""
                )
            self.fail(f"Unexpected gh call: {args}")

        with (
            patch.dict(
                os.environ,
                {
                    "GITHUB_EVENT_NAME": "issue_comment",
                    "GITHUB_REPOSITORY": "repository-owner/repository",
                    "GITHUB_SERVER_URL": "https://github.com",
                    "GITHUB_RUN_ID": "900",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "BUDGET_REASON": "limit_exhausted",
                    "BUDGET_ATTEMPTS": "6",
                    "BUDGET_LAST_RUN_ID": "899",
                    "BUDGET_LAST_ATTEMPT": "5",
                },
            ),
            patch("opencode_github.read_event", return_value=event),
            patch("opencode_github.gh", side_effect=gh_response),
            patch("sys.argv", ["opencode_github.py", "budget-report"]),
        ):
            main_command()

        self.assertEqual(calls[0][:2], ["pr", "view"])
        self.assertEqual(calls[1][:2], ["pr", "comment"])
        body = calls[1][calls[1].index("--body") + 1]
        self.assertIn("Статус: нужен человек", body)
        self.assertIn("`limit_exhausted`", body)
        self.assertIn("`current-head-sha`", body)
        self.assertIn(
            "https://github.com/repository-owner/repository/actions/runs/899?attempt=5",
            body,
        )
        self.assertIn(
            "https://github.com/repository-owner/repository/actions/runs/900?attempt=1",
            body,
        )


class RouteEventTests(unittest.TestCase):
    repository_owner = "repository-owner"

    def event(
        self,
        body,
        *,
        is_pr=False,
        login=repository_owner,
        pr_author=repository_owner,
        user_type="User",
    ):
        issue = {"number": 7}
        if is_pr:
            issue["pull_request"] = {"url": "https://api.github.com/repos/a/b/pulls/7"}
            issue["user"] = {"login": pr_author}
        return {
            "action": "created",
            "repository": {"owner": {"login": self.repository_owner}},
            "comment": {"body": body, "user": {"login": login, "type": user_type}},
            "issue": issue,
        }

    def test_only_repository_owner_can_invoke(self):
        route = route_event(
            "issue_comment",
            self.event("/oc ask explain this", login="external"),
            self.repository_owner,
        )
        self.assertEqual(route["mode"], "ignore")

    def test_pr_allows_ask_and_review_but_blocks_triage(self):
        for mode in ("ask", "review"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode} inspect this", is_pr=True),
                self.repository_owner,
            )
            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["target"], "pull_request")

        route = route_event(
            "issue_comment",
            self.event("/oc triage inspect this", is_pr=True),
            self.repository_owner,
        )
        self.assertEqual(route["mode"], "blocked")
        self.assertEqual(route["target"], "pull_request")
        self.assertIn("issues only", route["message"])

    def test_owner_authored_pr_allows_full_and_implement(self):
        for mode in ("full", "implement"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode} make the requested change", is_pr=True),
                self.repository_owner,
            )

            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["target"], "pull_request")

    def test_pr_not_authored_by_repository_owner_blocks_write_modes(self):
        for command in (
            "/oc implement fix this",
            "/oc implement-spec #3",
            "/oc full make a code change",
        ):
            route = route_event(
                "issue_comment",
                self.event(command, is_pr=True, pr_author="another-author"),
                self.repository_owner,
            )
            self.assertEqual(route["mode"], "blocked")

    def test_inline_diff_comments_route_supported_modes_with_anchor(self):
        for mode in ("ask", "full", "implement"):
            event = {
                "action": "created",
                "repository": {"owner": {"login": self.repository_owner}},
                "comment": {
                    "id": 700,
                    "body": f"/oc {mode} fix this line",
                    "user": {
                        "login": self.repository_owner,
                        "type": "User",
                    },
                    "path": "src/example.py",
                    "line": 12,
                    "original_line": 11,
                    "side": "RIGHT",
                    "start_line": 10,
                    "start_side": "RIGHT",
                    "diff_hunk": "@@ -8,4 +8,5 @@\n+new code",
                },
                "pull_request": {
                    "number": 7,
                    "user": {"login": self.repository_owner},
                },
            }

            route = route_event(
                "pull_request_review_comment",
                event,
                self.repository_owner,
            )

            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["target"], "pull_request")
            self.assertEqual(route["number"], 7)
            self.assertEqual(route["inline_comment"]["thread_id"], 700)
            self.assertEqual(
                route["inline_comment"],
                {
                    "thread_id": 700,
                    "path": "src/example.py",
                    "line": 12,
                    "original_line": 11,
                    "side": "RIGHT",
                    "start_line": 10,
                    "start_side": "RIGHT",
                    "diff_hunk": "@@ -8,4 +8,5 @@\n+new code",
                },
            )

    def test_inline_ask_allows_shorthand_and_prs_by_other_authors(self):
        for body in (
            "/oc ask explain this line",
            "/oc explain this line",
        ):
            event = {
                "action": "created",
                "comment": {
                    "id": 701,
                    "body": body,
                    "user": {
                        "login": self.repository_owner,
                        "type": "User",
                    },
                },
                "pull_request": {
                    "number": 7,
                    "user": {"login": "another-author"},
                },
            }

            route = route_event(
                "pull_request_review_comment",
                event,
                self.repository_owner,
            )

            self.assertEqual(route["mode"], "ask")
            self.assertEqual(route["prompt"], "explain this line")
            self.assertEqual(route["target"], "pull_request")
            self.assertEqual(route["inline_comment"]["thread_id"], 701)

    def test_inline_reply_routes_to_root_review_comment(self):
        event = {
            "action": "created",
            "comment": {
                "id": 701,
                "in_reply_to_id": 700,
                "body": "/oc ask explain this line",
                "user": {"login": self.repository_owner, "type": "User"},
            },
            "pull_request": {
                "number": 7,
                "user": {"login": "another-author"},
            },
        }

        route = route_event(
            "pull_request_review_comment",
            event,
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "ask")
        self.assertEqual(route["inline_comment"]["thread_id"], 700)

    def test_inline_bare_ask_routes_to_help_in_review_thread(self):
        event = {
            "action": "created",
            "comment": {
                "id": 700,
                "body": "/oc ask",
                "user": {"login": self.repository_owner, "type": "User"},
            },
            "pull_request": {
                "number": 7,
                "user": {"login": "another-author"},
            },
        }

        route = route_event(
            "pull_request_review_comment",
            event,
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "help")
        self.assertEqual(route["inline_comment"]["thread_id"], 700)

    def test_route_exports_inline_output_for_workflow_conditions(self):
        event = {
            "action": "created",
            "repository": {"owner": {"login": self.repository_owner}},
            "comment": {
                "id": 700,
                "body": "/oc ask explain this line",
                "user": {"login": self.repository_owner, "type": "User"},
            },
            "pull_request": {
                "number": 7,
                "user": {"login": "another-author"},
            },
        }

        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "github-output"
            with (
                patch.dict(
                    os.environ,
                    {
                        "GITHUB_EVENT_NAME": "pull_request_review_comment",
                        "GITHUB_REPOSITORY": "repository-owner/project",
                        "GITHUB_OUTPUT": str(output_path),
                    },
                ),
                patch("opencode_github.read_event", return_value=event),
            ):
                route_command()

            output = output_path.read_text(encoding="utf-8")

        self.assertIn("mode=ask\n", output)
        self.assertIn("inline=true\n", output)

    def test_inline_command_requires_owner_authored_pr(self):
        event = {
            "action": "created",
            "repository": {"owner": {"login": self.repository_owner}},
            "comment": {
                "body": "/oc implement fix this",
                "user": {"login": self.repository_owner, "type": "User"},
                "path": "src/example.py",
                "line": 12,
            },
            "pull_request": {
                "number": 7,
                "user": {"login": "another-author"},
            },
        }

        route = route_event(
            "pull_request_review_comment",
            event,
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "blocked")
        self.assertEqual(route["target"], "pull_request")

    def test_inline_command_requires_repository_owner_commenter(self):
        event = {
            "action": "created",
            "repository": {"owner": {"login": self.repository_owner}},
            "comment": {
                "body": "/oc implement fix this",
                "user": {"login": "external", "type": "User"},
                "path": "src/example.py",
                "line": 12,
            },
            "pull_request": {
                "number": 7,
                "user": {"login": self.repository_owner},
            },
        }

        route = route_event(
            "pull_request_review_comment",
            event,
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "ignore")

    def test_inline_comments_still_ignore_unsupported_modes(self):
        for mode in ("review", "triage", "implement-spec"):
            event = {
                "action": "created",
                "repository": {"owner": {"login": self.repository_owner}},
                "comment": {
                    "body": f"/oc {mode} explain this line",
                    "user": {"login": self.repository_owner, "type": "User"},
                },
                "pull_request": {
                    "number": 7,
                    "user": {"login": self.repository_owner},
                },
            }

            route = route_event(
                "pull_request_review_comment",
                event,
                self.repository_owner,
            )

            self.assertEqual(route["mode"], "ignore")

    def test_argument_free_review_runs_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc review", is_pr=True),
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "review")
        self.assertEqual(route["target"], "pull_request")
        self.assertEqual(route["prompt"], "")

    def test_argument_free_triage_is_blocked_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc triage", is_pr=True),
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "blocked")
        self.assertEqual(route["target"], "pull_request")
        self.assertEqual(route["prompt"], "")
        self.assertIn("issues only", route["message"])

    def test_argument_free_review_requests_help_on_issue(self):
        route = route_event(
            "issue_comment",
            self.event("/oc review"),
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "help")
        self.assertIn("PR", route["message"])

    def test_argument_free_triage_and_implement_run_on_issue(self):
        for mode in ("triage", "implement", "implement-spec"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode}"),
                self.repository_owner,
            )

            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["prompt"], "")

    def test_argument_free_implement_runs_on_owner_authored_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc implement", is_pr=True),
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "implement")

    def test_implement_spec_stays_blocked_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc implement-spec", is_pr=True),
            self.repository_owner,
        )

        self.assertEqual(route["mode"], "blocked")

    def test_issue_opened_and_reopened_start_auto_triage(self):
        for action in ("opened", "reopened"):
            route = route_event(
                "issues",
                {"action": action, "issue": {"number": 42}},
                self.repository_owner,
            )
            self.assertEqual(route["mode"], "auto-triage")
            self.assertEqual(route["number"], 42)

    def test_bot_authored_issues_are_not_auto_triaged(self):
        bot_authors = (
            {"login": "automation", "type": "Bot"},
            {"login": "github-actions[bot]", "type": "User"},
        )

        for action in ("opened", "reopened"):
            for author in bot_authors:
                with self.subTest(action=action, author=author):
                    route = route_event(
                        "issues",
                        {
                            "action": action,
                            "issue": {"number": 42, "user": author},
                        },
                        self.repository_owner,
                    )

                    self.assertEqual(route["mode"], "ignore")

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
                self.repository_owner,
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
                self.repository_owner,
        )

        self.assertEqual(route["mode"], "auto-triage")
        self.assertEqual(route["action"], "reopened")


class AutomaticReviewRouteTests(unittest.TestCase):
    def route(self, event):
        with tempfile.TemporaryDirectory() as directory:
            event_path = Path(directory) / "event.json"
            output_path = Path(directory) / "output.txt"
            event_path.write_text(json.dumps(event), encoding="utf-8")
            with (
                patch.dict(
                    os.environ,
                    {
                        "GITHUB_EVENT_NAME": "pull_request",
                        "GITHUB_EVENT_PATH": str(event_path),
                        "GITHUB_REPOSITORY": "realw98/example",
                        "GITHUB_OUTPUT": str(output_path),
                    },
                ),
                patch("sys.argv", ["opencode_github.py", "route"]),
            ):
                main_command()

            outputs = dict(
                line.split("=", maxsplit=1)
                for line in output_path.read_text(encoding="utf-8").splitlines()
            )
            return json.loads(outputs["data"])

    @staticmethod
    def pull_request_event(*, action="opened", draft=False, head_repository=None):
        return {
            "action": action,
            "repository": {
                "full_name": "realw98/example",
                "owner": {"login": "realw98"},
            },
            "pull_request": {
                "number": 32,
                "draft": draft,
                "head": {
                    "sha": "a" * 40,
                    "repo": {
                        "full_name": head_repository or "realw98/example",
                    },
                },
                "base": {"sha": "b" * 40},
            },
        }

    def test_internal_pull_request_routes_with_fixed_comparison_shas(self):
        for action in ("opened", "synchronize", "reopened", "ready_for_review"):
            with self.subTest(action=action):
                route = self.route(self.pull_request_event(action=action))

                self.assertEqual(route["mode"], "review")
                self.assertEqual(route["target"], "pull_request")
                self.assertEqual(route["number"], 32)
                self.assertTrue(route["automatic"])
                self.assertEqual(route["head_sha"], "a" * 40)
                self.assertEqual(route["base_sha"], "b" * 40)

    def test_pull_request_with_malformed_comparison_sha_is_ignored(self):
        event = self.pull_request_event()
        event["pull_request"]["head"]["sha"] = "not-a-commit"

        self.assertEqual(self.route(event)["mode"], "ignore")

    def test_fork_and_draft_pull_requests_are_ignored(self):
        fork_event = self.pull_request_event(head_repository="fork/example")
        draft_event = self.pull_request_event(draft=True)

        self.assertEqual(self.route(fork_event)["mode"], "ignore")
        self.assertEqual(self.route(draft_event)["mode"], "ignore")

    def test_unsupported_pull_request_actions_are_ignored(self):
        event = self.pull_request_event(action="closed")

        self.assertEqual(self.route(event)["mode"], "ignore")


class AutomaticReviewHeadCheckTests(unittest.TestCase):
    def run_head_check(self, actual_head_sha):
        route = {
            "mode": "review",
            "target": "pull_request",
            "number": 32,
            "automatic": True,
            "head_sha": "a" * 40,
        }
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "output.txt"
            with (
                patch.dict(
                    os.environ,
                    {
                        "GITHUB_OUTPUT": str(output_path),
                        "ROUTE_DATA": json.dumps(route),
                    },
                ),
                patch("sys.argv", ["opencode_github.py", "head-check"]),
                patch(
                    "opencode_github.gh",
                    return_value=fake_completed(stdout=actual_head_sha),
                ),
            ):
                main_command()

            return dict(
                line.split("=", maxsplit=1)
                for line in output_path.read_text(encoding="utf-8").splitlines()
            )

    def test_outdated_pull_request_head_is_marked_not_current(self):
        outputs = self.run_head_check("c" * 40)

        self.assertEqual(outputs["current"], "false")
        self.assertEqual(outputs["actual_head_sha"], "c" * 40)


class AutomaticReviewCommentTests(unittest.TestCase):
    head_sha = "a" * 40

    def publish(self, comments):
        route = {
            "mode": "review",
            "target": "pull_request",
            "number": 32,
            "automatic": True,
            "head_sha": self.head_sha,
        }
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text("## Standards\nNo findings.\n", encoding="utf-8")
            with (
                patch.dict(
                    os.environ,
                    {
                        "GITHUB_REPOSITORY": "realw98/example",
                        "GH_TOKEN": "test-token",
                        "RESULT_FILE": str(result_path),
                        "ROUTE_DATA": json.dumps(route),
                    },
                ),
                patch("sys.argv", ["opencode_github.py", "post-auto-review"]),
                patch(
                    "opencode_github.gh",
                    return_value=fake_completed(stdout=json.dumps([comments])),
                ) as github,
            ):
                main_command()

            return github

    def test_auto_review_updates_the_existing_bot_comment_with_the_head_sha(self):
        comments = [
            {
                "id": 701,
                "body": "<!-- opencode-auto-review -->\nold result",
                "user": {"login": "github-actions[bot]", "type": "Bot"},
            }
        ]

        github = self.publish(comments)

        update_calls = [
            call.args[0]
            for call in github.call_args_list
            if "--method" in call.args[0]
        ]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0][1:3], ["--method", "PATCH"])
        self.assertIn("issues/comments/701", update_calls[0][3])
        body = next(item[5:] for item in update_calls[0] if item.startswith("body="))
        self.assertIn("<!-- opencode-auto-review -->", body)
        self.assertIn(self.head_sha, body)
        self.assertIn("No findings.", body)

    def test_auto_review_does_not_update_a_human_comment_with_the_marker(self):
        comments = [
            {
                "id": 702,
                "body": "<!-- opencode-auto-review -->\nspoofed result",
                "user": {"login": "contributor", "type": "User"},
            }
        ]

        github = self.publish(comments)

        write_calls = [
            call.args[0]
            for call in github.call_args_list
            if "--method" in call.args[0]
        ]
        self.assertEqual(len(write_calls), 1)
        self.assertEqual(write_calls[0][2], "POST")
        self.assertIn("/issues/32/comments", write_calls[0][3])
        body = next(item[5:] for item in write_calls[0] if item.startswith("body="))
        self.assertIn(self.head_sha, body)
        self.assertIn("No findings.", body)


class InlineReplyTests(unittest.TestCase):
    def test_post_body_replies_to_inline_review_thread(self):
        body = "The change validates this boundary."
        route_data = {
            "target": "pull_request",
            "number": 7,
            "inline_comment": {"thread_id": 700},
        }

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {
                    "ROUTE_DATA": json.dumps(route_data),
                    "RESULT_FILE": str(Path(directory) / "response.md"),
                    "GITHUB_REPOSITORY": "repository-owner/project",
                },
                clear=True,
            ),
            patch("opencode_github.gh") as gh_mock,
        ):
            post_body(
                "pull_request",
                7,
                body,
                token_env="GH_TOKEN",
            )

        gh_mock.assert_called_once_with(
            [
                "api",
                "repos/{owner}/{repo}/pulls/7/comments/700/replies",
                "-f",
                f"body={body}",
            ],
            token_env="GH_TOKEN",
        )

    def test_inline_reply_failure_falls_back_to_pr_conversation(self):
        body = "Implementation is ready."
        route_data = {
            "target": "pull_request",
            "number": 7,
            "inline_comment": {"thread_id": 700},
        }

        with tempfile.TemporaryDirectory() as directory:
            response_path = Path(directory) / "response.md"
            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(response_path),
                        "GITHUB_REPOSITORY": "repository-owner/project",
                    },
                    clear=True,
                ),
                patch(
                    "opencode_github.gh",
                    side_effect=[
                        subprocess.CalledProcessError(1, ["gh", "api"]),
                        None,
                    ],
                ) as gh_mock,
            ):
                post_body("pull_request", 7, body)

            self.assertEqual(gh_mock.call_count, 2)
            self.assertEqual(
                gh_mock.call_args_list[1].args[0][:3],
                ["pr", "comment", "7"],
            )
            posted_body = response_path.read_text(encoding="utf-8")
            self.assertIn(
                "could not be attached to the inline review thread",
                posted_body,
            )
            self.assertIn(body, posted_body)

    def test_inline_reply_without_thread_id_falls_back_to_pr_conversation(self):
        body = "The thread is no longer available."
        route_data = {
            "target": "pull_request",
            "number": 7,
            "inline_comment": {},
        }

        with tempfile.TemporaryDirectory() as directory:
            response_path = Path(directory) / "response.md"
            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(response_path),
                        "GITHUB_REPOSITORY": "repository-owner/project",
                    },
                    clear=True,
                ),
                patch("opencode_github.gh") as gh_mock,
            ):
                post_body("pull_request", 7, body)

            gh_mock.assert_called_once()
            self.assertEqual(
                gh_mock.call_args.args[0][:3],
                ["pr", "comment", "7"],
            )
            self.assertIn(
                "could not be attached to the inline review thread",
                response_path.read_text(encoding="utf-8"),
            )

    def test_implementation_failure_posts_a_generic_message(self):
        route_data = {
            "mode": "implement",
            "target": "pull_request",
            "number": 7,
            "inline_comment": {"thread_id": 700},
        }

        with (
            patch.dict(os.environ, {"ROUTE_DATA": json.dumps(route_data)}),
            patch("opencode_github.post_body") as post,
        ):
            report_execution_failure()

        post.assert_called_once_with(
            "pull_request",
            7,
            "OpenCode could not complete this implementation. Check the "
            "workflow run for details; changes may be incomplete.",
        )

    def test_full_failure_posts_a_generic_message(self):
        route_data = {
            "mode": "full",
            "target": "pull_request",
            "number": 7,
            "inline_comment": {"thread_id": 700},
        }

        with (
            patch.dict(os.environ, {"ROUTE_DATA": json.dumps(route_data)}),
            patch("opencode_github.post_body") as post,
        ):
            report_execution_failure()

        post.assert_called_once_with(
            "pull_request",
            7,
            "OpenCode could not complete the full request. Check the workflow "
            "run for details; partial changes may already have been made.",
        )


class TriageCompletionTests(unittest.TestCase):
    def test_triage_failure_posts_generic_comment(self):
        route_data = {
            "mode": "triage",
            "target": "issue",
            "number": 42,
        }

        with (
            patch.dict(os.environ, {"ROUTE_DATA": json.dumps(route_data)}),
            patch("opencode_github.post_body") as post,
        ):
            post_triage_failure()

        post.assert_called_once_with(
            "issue",
            42,
            "> *This was generated by AI during triage.*\n\n"
            "Triage could not be completed. Please check the current labels "
            "before retrying `/oc triage`.",
        )

    def test_manual_triage_applies_labels_and_posts_optional_comment(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text(
                json.dumps(
                    {
                        "category": "bug",
                        "state": "needs-info",
                        "comment": "Please include the missing reproduction steps.",
                    }
                ),
                encoding="utf-8",
            )
            route_data = {
                "mode": "triage",
                "target": "issue",
                "number": 42,
            }

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(result_path),
                    },
                ),
                patch("opencode_github.apply_labels") as apply,
                patch("opencode_github.post_body") as post,
            ):
                complete_triage()

        apply.assert_called_once_with("issue", 42, "bug", "needs-info")
        post.assert_called_once_with(
            "issue",
            42,
            "> *This was generated by AI during triage.*\n\n"
            "Please include the missing reproduction steps.",
        )

    def test_manual_triage_without_comment_only_applies_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text(
                json.dumps(
                    {
                        "category": "enhancement",
                        "state": "needs-triage",
                        "comment": "",
                    }
                ),
                encoding="utf-8",
            )
            route_data = {
                "mode": "triage",
                "target": "issue",
                "number": 42,
            }

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(result_path),
                    },
                ),
                patch("opencode_github.apply_labels") as apply,
                patch("opencode_github.post_body") as post,
            ):
                complete_triage()

        apply.assert_called_once_with(
            "issue", 42, "enhancement", "needs-triage"
        )
        post.assert_not_called()

    def test_invalid_manual_result_keeps_labels_and_posts_failure_comment(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text("not valid triage JSON", encoding="utf-8")
            route_data = {
                "mode": "triage",
                "target": "issue",
                "number": 42,
            }

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(result_path),
                    },
                ),
                patch("opencode_github.apply_labels") as apply,
                patch("opencode_github.post_body") as post,
            ):
                with self.assertRaisesRegex(RuntimeError, "valid category/state"):
                    complete_triage()

        apply.assert_not_called()
        post.assert_called_once_with(
            "issue",
            42,
            "> *This was generated by AI during triage.*\n\n"
            "Triage could not be completed. Please check the current labels "
            "before retrying `/oc triage`.",
        )

    def test_label_failure_posts_failure_comment_and_propagates_error(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text(
                json.dumps(
                    {
                        "category": "bug",
                        "state": "needs-triage",
                        "comment": "",
                    }
                ),
                encoding="utf-8",
            )
            route_data = {
                "mode": "triage",
                "target": "issue",
                "number": 42,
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
                    "opencode_github.apply_labels",
                    side_effect=RuntimeError("GitHub update failed"),
                ) as apply,
                patch("opencode_github.post_body") as post,
            ):
                with self.assertRaisesRegex(RuntimeError, "GitHub update failed"):
                    complete_triage()

        apply.assert_called_once_with("issue", 42, "bug", "needs-triage")
        post.assert_called_once()

    def test_optional_comment_failure_does_not_roll_back_applied_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "triage-result.json"
            result_path.write_text(
                json.dumps(
                    {
                        "category": "bug",
                        "state": "needs-triage",
                        "comment": "A useful note.",
                    }
                ),
                encoding="utf-8",
            )
            route_data = {
                "mode": "triage",
                "target": "issue",
                "number": 42,
            }

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "RESULT_FILE": str(result_path),
                    },
                ),
                patch("opencode_github.apply_labels") as apply,
                patch(
                    "opencode_github.post_body",
                    side_effect=RuntimeError("Comment failed"),
                ) as post,
            ):
                with self.assertRaisesRegex(RuntimeError, "Comment failed"):
                    complete_triage()

        apply.assert_called_once_with("issue", 42, "bug", "needs-triage")
        post.assert_called_once()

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
        {"GITHUB_REPOSITORY": "owner/repo"},
        clear=True,
    )
    @patch("opencode_github.subprocess.run")
    def test_gh_api_endpoint_does_not_get_an_unsupported_repo_flag(self, run):
        gh(["api", "repos/owner/repo/actions/runs"])

        self.assertEqual(
            run.call_args.args[0],
            ["gh", "api", "repos/owner/repo/actions/runs"],
        )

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


class AskShellPermissionsTests(unittest.TestCase):
    """Effective ask policy for shell commands.

    OpenCode matches whole-value wildcards (`*` is any run of characters,
    `?` is one), the last matching rule wins, and a shell pattern ending in
    ` *` also matches the command without arguments. These tests model that
    documented matching against `.github/opencode-ci.json`. Pattern rules do
    not validate argv, so the assertions describe the intended surface, not
    a strict sandbox guarantee.
    """

    @staticmethod
    def ask_permissions():
        repository_root = Path(__file__).resolve().parents[2]
        config = json.loads(
            (repository_root / ".github" / "opencode-ci.json").read_text(
                encoding="utf-8"
            )
        )
        return config["agents"]["ask"]["permissions"]

    @staticmethod
    def wildcard_fullmatch(pattern, value):
        parts = []
        for character in pattern:
            if character == "*":
                parts.append(".*")
            elif character == "?":
                parts.append(".")
            else:
                parts.append(re.escape(character))
        return re.fullmatch("".join(parts), value) is not None

    @classmethod
    def rule_matches(cls, pattern, value):
        if cls.wildcard_fullmatch(pattern, value):
            return True
        return pattern.endswith(" *") and cls.wildcard_fullmatch(
            pattern[:-2], value
        )

    @classmethod
    def evaluate(cls, action, resource):
        effect = "deny"
        for rule in cls.ask_permissions():
            if cls.rule_matches(rule["action"], action) and cls.rule_matches(
                rule["resource"], resource
            ):
                effect = rule["effect"]
        return effect

    @classmethod
    def shell_effect(cls, command):
        # The OpenCode scanner extracts subcommands and applies the rules to
        # each one, so a compound command passes only when every part is
        # allowed. Dynamic syntax such as substitution cannot be analyzed
        # safely and fails closed while deny rules exist.
        if "$(" in command or "`" in command:
            return "deny"
        parts = [
            part
            for part in re.split(r"\s*(?:&&|\|\||;|\||\n)\s*", command)
            if part
        ]
        effects = [cls.evaluate("shell", part) for part in parts]
        return "allow" if all(effect == "allow" for effect in effects) else "deny"

    def test_read_only_git_commands_are_allowed(self):
        for command in (
            "git log",
            "git log --oneline -n 20",
            "git show",
            "git show HEAD --stat",
            "git show 76cee4f:README.md",
            "git diff",
            "git diff HEAD~3 --stat",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "allow")

    def test_read_only_gh_commands_are_allowed(self):
        for command in (
            "gh issue view 16",
            "gh issue view 16 --json body,comments",
            "gh issue list --state all --limit 30",
            "gh pr view 7",
            "gh pr view 7 --json baseRefName,headRefOid",
            "gh pr list --limit 20",
            "gh pr diff 7",
            "gh pr diff 7 --color never",
            "gh repo view",
            "gh repo view --json description",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "allow")


    def test_known_dangerous_git_arguments_are_denied(self):
        for command in (
            "git log --output=/tmp/x",
            "git log --output /tmp/x",
            "git log --ext-diff",
            "git log --textconv",
            "git show --output=/tmp/x",
            "git show --ext-diff",
            "git show --textconv",
            "git diff --output=/tmp/x",
            "git diff --ext-diff",
            "git diff --textconv",
            "git diff --no-index /etc/hosts /etc/passwd",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_git_show_env_paths_mirror_the_read_deny(self):
        # `git show <rev>:<path>` reaches shell, not the read tool, so the
        # .env deny needs a shell-side mirror; .env.example stays readable,
        # matching the read policy.
        for command in (
            "git show HEAD:backend/.env",
            "git show 76cee4f:.env",
            "git show HEAD:frontend/.env.local",
            "git show HEAD:backend/.env --stat",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

        self.assertEqual(
            self.shell_effect("git show HEAD:.env.example"), "allow"
        )

    def test_gh_repository_overrides_and_external_urls_are_denied(self):
        for command in (
            "gh issue view 16 --repo other/other",
            "gh issue view 16 -R other/other",
            "gh issue view https://github.com/other/other/issues/5",
            "gh issue list --repo other/other",
            "gh issue list -R other/other",
            "gh pr view 7 --repo other/other",
            "gh pr view 7 -R other/other",
            "gh pr view https://github.com/other/other/pull/5",
            "gh pr list --repo other/other",
            "gh pr list -R other/other",
            "gh pr diff 7 --repo other/other",
            "gh pr diff 7 -R other/other",
            "gh pr diff https://github.com/other/other/pull/5",
            "gh repo view other/other",
            "gh repo view https://github.com/other/other",
            "gh repo view --repo other/other",
            "gh repo view -R other/other",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")


    def test_git_writes_and_unlisted_git_commands_stay_denied(self):
        for command in (
            "git push origin main",
            "git fetch origin",
            "git checkout main",
            "git switch -c feature",
            "git config user.name x",
            "git commit -m x",
            "git add -A",
            "git clone https://example.com/x",
            "git init",
            "git tag v1",
            "git apply patch.diff",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_git_global_options_before_the_subcommand_stay_denied(self):
        for command in (
            "git -C /tmp log",
            "git --git-dir=/tmp/repo.git log",
            "git --work-tree=/tmp log",
            "git --no-pager log",
            "git -c diff.external=evil log",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_gh_commands_outside_the_allowlist_stay_denied(self):
        for command in (
            "gh api repos/owner/repo",
            "gh search issues error",
            "gh auth status",
            "gh auth login",
            "gh config set editor vim",
            "gh issue close 5",
            "gh issue comment 5 --body hi",
            "gh issue create --title x",
            "gh issue edit 5",
            "gh pr create --title x",
            "gh pr merge 7",
            "gh pr close 7",
            "gh pr checkout 7",
            "gh run watch",
            "gh secret list",
            "gh workflow list",
            "gh release list",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_arbitrary_shell_stays_denied(self):
        for command in (
            "rm -rf /",
            "python3 -c print('hi')",
            "curl https://example.com",
            "cat /etc/passwd",
            "echo hi",
            "make check",
            "node -e 1",
            "bash -c ls",
            "GH_REPO=other/other gh issue view 5",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_pipeline_denies_when_any_subcommand_is_denied(self):
        # The OpenCode scanner applies permission rules to every extracted
        # subcommand, so a pipeline or chain cannot smuggle a denied
        # command behind an allowed one.
        self.assertEqual(self.shell_effect("git log --oneline -n 5"), "allow")
        self.assertEqual(self.shell_effect("head -5"), "deny")
        self.assertEqual(
            self.shell_effect("git log --oneline | head -5"), "deny"
        )
        self.assertEqual(
            self.shell_effect("git log && git push origin main"), "deny"
        )
        self.assertEqual(self.shell_effect("git log; rm -rf /"), "deny")

    def test_dynamic_shell_syntax_fails_closed(self):
        for command in (
            "git log --format=$(git push origin main)",
            "git log `rm -rf /`",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_pager_and_no_index_arguments_are_denied(self):
        for command in (
            "git log --pager",
            "git show --pager",
            "git diff --pager",
            "git diff --no-index /etc/passwd /etc/hosts",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_post_subcommand_no_pager_stays_allowed(self):
        # `--no-pager` after the subcommand is safe; only the pre-subcommand
        # `git --no-pager ...` form is denied as an unlisted command.
        self.assertEqual(
            self.shell_effect("git log --no-pager --stat"), "allow"
        )
        self.assertEqual(self.shell_effect("git diff --no-ext-diff HEAD"), "allow")

    def test_git_boundary_option_forms_stay_denied(self):
        for command in (
            "git -C/tmp log",
            "git -c pager.log=less log",
            "git --git-dir /tmp/repo.git log",
            "git --work-tree /tmp log",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.shell_effect(command), "deny")

    def test_edit_and_other_tool_actions_stay_denied(self):
        for action in ("edit", "write", "subagent", "webfetch", "websearch"):
            with self.subTest(action=action):
                self.assertEqual(self.evaluate(action, "anything"), "deny")

    def test_read_tools_keep_their_existing_posture(self):
        self.assertEqual(self.evaluate("read", "README.md"), "allow")
        self.assertEqual(self.evaluate("read", ".env"), "deny")
        self.assertEqual(self.evaluate("read", "frontend/.env"), "deny")
        self.assertEqual(self.evaluate("read", ".env.example"), "allow")


class AskWorkflowTests(unittest.TestCase):
    @staticmethod
    def workflow():
        repository_root = Path(__file__).resolve().parents[2]
        return (
            repository_root / ".github" / "workflows" / "opencode.yml"
        ).read_text(encoding="utf-8")

    @classmethod
    def job(cls, name):
        workflow = cls.workflow()
        header = f"\n  {name}:\n"
        start = workflow.index(header)
        next_job = re.compile(r"\n  [a-zA-Z][a-zA-Z-]*:\n").search(
            workflow, start + len(header)
        )
        return workflow[start : next_job.start() if next_job else len(workflow)]

    @staticmethod
    def step(job_text, name):
        marker = f"- name: {name}\n"
        start = job_text.index(marker)
        next_step = job_text.find("\n      - name:", start + len(marker))
        return job_text[start : next_step if next_step != -1 else len(job_text)]

    def test_ask_checkout_provides_reachable_git_history(self):
        checkout = self.step(self.job("ask"), "Check out repository")

        self.assertIn("fetch-depth: 0", checkout)
        self.assertIn("persist-credentials: false", checkout)

    def test_ask_agent_step_receives_github_token_and_default_repo(self):
        run = self.step(self.job("ask"), "Run read-only agent")

        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", run)
        self.assertIn("GH_REPO: ${{ github.repository }}", run)
        self.assertIn("GIT_PAGER: cat", run)
        self.assertNotIn("OPENCODE_PUBLISH_TOKEN", run)
        self.assertNotIn("GH_TOKEN:", run)

    def test_ask_job_never_receives_the_publish_token(self):
        self.assertNotIn("OPENCODE_PUBLISH_TOKEN", self.job("ask"))

    def test_ask_job_keeps_its_documented_token_scopes(self):
        ask = self.job("ask")

        self.assertIn("actions: read", ask)
        self.assertIn("issues: write", ask)
        self.assertIn("pull-requests: write", ask)


class ImplementationWorkflowTests(unittest.TestCase):
    @staticmethod
    def workflow():
        repository_root = Path(__file__).resolve().parents[2]
        return (
            repository_root / ".github" / "workflows" / "opencode.yml"
        ).read_text(encoding="utf-8")

    @classmethod
    def job(cls, name):
        workflow = cls.workflow()
        header = f"\n  {name}:\n"
        start = workflow.index(header)
        next_job = re.compile(r"\n  [a-zA-Z][a-zA-Z-]*:\n").search(
            workflow, start + len(header)
        )
        return workflow[start : next_job.start() if next_job else len(workflow)]

    @staticmethod
    def step(job_text, name):
        marker = f"- name: {name}\n"
        start = job_text.index(marker)
        next_step = job_text.find("\n      - name:", start + len(marker))
        return job_text[start : next_step if next_step != -1 else len(job_text)]

    def test_inline_review_comments_trigger_only_on_creation(self):
        self.assertIn(
            "pull_request_review_comment:\n    types: [created]",
            self.workflow(),
        )

    def test_pr_budget_run_name_requires_owner_prefix_and_pr_target(self):
        run_name = (
            self.workflow()
            .split("run-name:", maxsplit=1)[1]
            .split("\non:", maxsplit=1)[0]
        )

        self.assertIn("github.event.issue.pull_request", run_name)
        self.assertIn("github.event_name == 'pull_request_review_comment'", run_name)
        self.assertIn(
            "github.event.comment.user.login == github.repository_owner", run_name
        )
        self.assertIn("github.event.comment.user.type != 'Bot'", run_name)
        self.assertIn("startsWith(github.event.comment.body, '/oc')", run_name)
        self.assertIn("startsWith(github.event.comment.body, '/opencode')", run_name)
        self.assertIn("oc-budget-v1:pr:{0}:comment:{1}", run_name)

    def test_admission_job_reads_history_and_checks_the_current_run(self):
        budget = self.job("budget")

        self.assertIn("actions: read", budget)
        self.assertIn("python3 .github/scripts/opencode_github.py budget-check", budget)
        self.assertIn("outputs:", budget)

    def test_all_model_jobs_wait_for_budget_and_recheck_before_invocation(self):
        model_steps = {
            "ask": "Run read-only agent",
            "triage": "Classify issue",
            "review": "Review without write access",
            "implement": "Run implementation agent",
            "full": "Run the full owner-authorized agent",
        }
        for job_name, step_name in model_steps.items():
            with self.subTest(job=job_name):
                job = self.job(job_name)
                self.assertIn("needs: [route, budget]", job)
                self.assertIn("actions: read", job)
                budget_check = self.step(job, "Recheck PR budget before model")
                agent = self.step(job, step_name)
                self.assertLess(job.index(budget_check), job.index(agent))
                self.assertIn("steps.pr-budget.outputs.allowed == 'true'", agent)

    def test_budget_report_comments_on_exhaustion_without_running_a_model(self):
        report = self.job("budget-report")

        self.assertIn(
            "needs: [route, budget, ask, triage, review, implement, full]",
            report,
        )
        self.assertIn("BUDGET_REASON:", report)
        self.assertIn("budget-report", report)
        self.assertIn("pull-requests: write", report)

    def test_help_job_uses_admission_gate_without_worker_recheck(self):
        help_job = self.job("reply-help")
        reply = self.step(help_job, "Reply with command guidance")

        self.assertIn("needs: [route, budget]", help_job)
        self.assertNotIn("actions: read", help_job)
        self.assertNotIn("Recheck PR budget before help", help_job)
        self.assertNotIn("steps.pr-budget.outputs.allowed", reply)

    def test_implementation_agent_gets_only_a_read_scoped_github_token(self):
        job = self.job("implement")
        agent = self.step(job, "Run implementation agent")

        self.assertIn("contents: read", job)
        self.assertIn("actions: read", job)
        self.assertIn("issues: read", job)
        self.assertIn("pull-requests: read", job)
        self.assertNotIn("contents: write", job)
        self.assertNotIn("issues: write", job)
        self.assertNotIn("pull-requests: write", job)
        self.assertIn("needs.route.outputs.mode == 'implement'", agent)
        self.assertIn("github.token", agent)
        self.assertNotIn("GITHUB_TOKEN:", agent)
        self.assertNotIn("OPENCODE_PUBLISH_TOKEN", agent)

    def test_agent_never_receives_the_write_token(self):
        job = self.job("implement")
        agent = self.step(job, "Run implementation agent")
        publisher = self.step(job, "Publish branch and PR")

        self.assertNotIn("OPENCODE_PUBLISH_TOKEN", agent)
        self.assertIn(
            "GH_TOKEN: ${{ secrets.OPENCODE_PUBLISH_TOKEN }}",
            publisher,
        )
        self.assertNotIn("GITHUB_TOKEN:", publisher)
        self.assertIn(
            "OPENCODE_PUBLISH_TOKEN: ${{ secrets.OPENCODE_PUBLISH_TOKEN }}",
            self.step(job, "Prepare implementation branch"),
        )

    def test_implementation_uses_the_trusted_controller_after_branch_checkout(self):
        job = self.job("implement")
        setup = job.index("- name: Set up OpenCode")
        prepare = job.index("- name: Prepare implementation branch")
        agent = self.step(job, "Run implementation agent")

        self.assertLess(setup, prepare)
        self.assertIn(
            "cp .github/scripts/opencode_github.py "
            '"$RUNNER_TEMP/opencode_github.py"',
            self.step(job, "Snapshot trusted OpenCode controller"),
        )
        self.assertIn(
            "python3 \"$RUNNER_TEMP/opencode_github.py\" run",
            agent,
        )
        self.assertIn(
            "OPENCODE_CONFIG: ${{ runner.temp }}/opencode-ci.json",
            agent,
        )
        self.assertIn('OPENCODE_DISABLE_PROJECT_CONFIG: "1"', agent)

    def test_all_event_checkouts_use_the_trusted_default_branch(self):
        workflow = self.workflow()
        self.assertEqual(
            workflow.count("uses: actions/checkout@"),
            workflow.count(
                "ref: ${{ github.event.repository.default_branch }}"
            ),
        )

    def test_full_job_does_not_precreate_a_branch(self):
        job = self.job("full")

        self.assertNotIn("prepare-branch", job)
        self.assertIn(
            "Choose a suitable non-default branch yourself",
            json.loads(
                (
                    Path(__file__).resolve().parents[2]
                    / ".github"
                    / "opencode-ci.json"
                ).read_text(encoding="utf-8")
            )["agents"]["full"]["system"],
        )

    def test_full_job_reports_failures_with_the_workflow_token(self):
        job = self.job("full")
        failure = self.step(job, "Report full-mode failure")
        snapshot = self.step(job, "Snapshot trusted failure reporter")

        self.assertIn(
            'cp .github/scripts/opencode_github.py "$RUNNER_TEMP/opencode_github.py"',
            snapshot,
        )
        self.assertIn(
            "if: ${{ failure() && needs.route.outputs.inline == 'true' && "
            "steps.pr-budget.outputs.allowed == 'true' }}",
            failure,
        )
        self.assertIn("GH_TOKEN: ${{ github.token }}", failure)
        self.assertIn(
            'python3 "$RUNNER_TEMP/opencode_github.py" execution-failure',
            failure,
        )

    def test_implementation_failure_notice_has_separate_write_scoped_job(self):
        job = self.job("implement-failure")
        self.assertIn("needs: [route, implement]", job)
        self.assertIn(
            "needs.implement.result == 'failure' && "
            "needs.route.outputs.inline == 'true'",
            job,
        )
        self.assertIn("issues: write", job)
        self.assertIn("pull-requests: write", job)
        self.assertIn("execution-failure", job)
        self.assertIn("ref: ${{ github.event.repository.default_branch }}", job)

        implementation = self.job("implement")
        self.assertNotIn("issues: write", implementation)
        self.assertNotIn("pull-requests: write", implementation)
        unavailable = self.step(implementation, "Explain unavailable PR branch")
        self.assertIn("branch-unavailable", unavailable)
        self.assertIn("needs.route.outputs.inline != 'true'", unavailable)

    def test_full_inline_instructions_leave_thread_reply_to_workflow(self):
        repository_root = Path(__file__).resolve().parents[2]
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        context_path = Path(temporary_directory.name) / "context.md"
        details = {
            "number": 7,
            "title": "Explain the validation change",
            "body": "PR body",
            "url": "https://example.com/pull/7",
            "state": "open",
            "labels": [],
            "comments": [],
            "baseRefName": "main",
            "baseRefOid": "base-sha",
        }
        route_data = {
            "mode": "full",
            "target": "pull_request",
            "number": 7,
            "prompt": "explain the validation change",
            "inline_comment": {
                "thread_id": 700,
                "path": "src/example.py",
                "line": 12,
            },
        }

        def gh_response(args, **_kwargs):
            if args[:2] == ["pr", "view"]:
                return type("Result", (), {"stdout": json.dumps(details)})()
            if args[:2] == ["pr", "diff"]:
                return type("Result", (), {"stdout": "PR patch"})()
            self.fail(f"Unexpected gh call: {args}")

        with (
            patch.dict(
                os.environ,
                {
                    "ROUTE_DATA": json.dumps(route_data),
                    "CONTEXT_FILE": str(context_path),
                    "GITHUB_EVENT_NAME": "pull_request_review_comment",
                },
            ),
            patch(
                "opencode_github.read_event",
                return_value={
                    "comment": {"body": "/oc full explain the validation change"}
                },
            ),
            patch("opencode_github.referenced_issue_context", return_value=[]),
            patch("opencode_github.gh", side_effect=gh_response),
        ):
            write_context()

        content = context_path.read_text(encoding="utf-8")
        fenced = re.search(r"```json\n(.*)\n```", content, re.DOTALL)
        context = json.loads(fenced.group(1))
        full_instructions = json.loads(
            (repository_root / ".github" / "opencode-ci.json").read_text(
                encoding="utf-8"
            )
        )["agents"]["full"]["system"]

        self.assertEqual(context["inline_comment"]["thread_id"], 700)
        self.assertIn(
            "trusted workflow publisher will reply to the inline review thread",
            content,
        )
        self.assertIn("do not post comments yourself", full_instructions)

    def test_full_job_posts_the_successful_agent_response(self):
        job = self.job("full")
        agent = self.step(job, "Run the full owner-authorized agent")
        publish = self.step(job, "Post full-mode response")

        self.assertIn("id: full-agent", agent)
        self.assertIn(
            "if: ${{ always() && steps.pr-budget.outputs.allowed == 'true' && "
            "steps.full-agent.outcome == 'success' }}",
            publish,
        )
        self.assertIn("GH_TOKEN: ${{ github.token }}", publish)
        self.assertIn("ROUTE_DATA: ${{ needs.route.outputs.data }}", publish)
        self.assertIn("RESULT_FILE: ${{ runner.temp }}/opencode-result.md", publish)
        self.assertIn(
            'python3 "$RUNNER_TEMP/opencode_github.py" post',
            publish,
        )
        self.assertLess(job.index(agent), job.index(publish))


class PRAutomationWorkflowTests(unittest.TestCase):
    repository_root = Path(__file__).resolve().parents[2]

    @classmethod
    def workflow(cls, name):
        return (
            cls.repository_root / ".github" / "workflows" / name
        ).read_text(encoding="utf-8")

    @staticmethod
    def job(workflow, name):
        header = f"\n  {name}:\n"
        start = workflow.index(header)
        next_job = re.compile(r"\n  [a-zA-Z][a-zA-Z-]*:\n").search(
            workflow, start + len(header)
        )
        return workflow[start : next_job.start() if next_job else len(workflow)]

    @staticmethod
    def step(job_text, name):
        marker = f"- name: {name}\n"
        start = job_text.index(marker)
        next_step = job_text.find("\n      - name:", start + len(marker))
        return job_text[start : next_step if next_step != -1 else len(job_text)]

    def test_auto_review_uses_the_agreed_pr_events_and_never_target_event(self):
        workflow = self.workflow("auto-review.yml")

        self.assertIn("pull_request:", workflow)
        self.assertIn(
            "types: [opened, synchronize, reopened, ready_for_review]",
            workflow,
        )
        self.assertNotIn("pull_request_target", workflow)
        self.assertIn(
            "github.event.pull_request.head.repo.full_name == github.repository",
            workflow,
        )

    def test_auto_review_shares_manual_pr_concurrency_group(self):
        workflow = self.workflow("auto-review.yml")
        manual_workflow = self.workflow("opencode.yml")
        auto_group = re.search(r"^  group: (.+)$", workflow, re.MULTILINE).group(1)
        manual_group = re.search(
            r"^  group: (.+)$", manual_workflow, re.MULTILINE
        ).group(1)

        self.assertEqual(auto_group, manual_group)
        self.assertIn("cancel-in-progress: false", workflow)

    def test_model_review_keeps_the_trusted_context_and_step_scoped_secret(self):
        workflow = self.workflow("auto-review.yml")
        review = self.job(workflow, "review")
        model = self.step(review, "Review without write access")
        pre_model_head = self.step(review, "Check PR head before model")
        pre_publish_head = self.step(review, "Check PR head before publishing")
        publisher = self.step(review, "Update automatic review comment")

        self.assertIn(
            "ref: ${{ github.event.repository.default_branch }}",
            review,
        )
        self.assertIn("actions: read", review)
        self.assertIn("issues: write", review)
        self.assertIn("pull-requests: write", review)
        self.assertIn(
            "OPENCODE_API_KEY: ${{ secrets.OPENCODE_API_KEY }}",
            model,
        )
        self.assertNotIn("GH_TOKEN:", model)
        self.assertIn("head-check", review)
        self.assertIn("post-auto-review", review)
        self.assertLess(review.index(pre_model_head), review.index(model))
        self.assertLess(review.index(model), review.index(pre_publish_head))
        self.assertLess(review.index(pre_publish_head), review.index(publisher))
        self.assertNotIn("contents: write", review)
        self.assertNotIn("OPENCODE_PUBLISH_TOKEN", review)

    def test_pr_e2e_job_checks_exact_head_without_secrets_and_uploads_artifacts(self):
        workflow = self.workflow("quality-gates.yml")
        e2e = self.job(workflow, "e2e-pr")
        checkout = self.step(e2e, "Check out exact pull request head")
        upload = self.step(e2e, "Upload Playwright results and traces")

        self.assertIn("github.event_name == 'pull_request'", e2e)
        self.assertIn(
            "ref: ${{ github.event.pull_request.head.sha }}",
            checkout,
        )
        self.assertIn("persist-credentials: false", checkout)
        self.assertNotIn("secrets.", e2e)
        self.assertNotIn("OPENCODE_API_KEY", e2e)
        self.assertIn("if: ${{ always() }}", upload)
        self.assertIn("retention-days: 14", upload)
        self.assertIn("github.event.pull_request.head.sha", upload)
        self.assertIn("playwright-report", upload)
        self.assertIn("test-results", upload)

    def test_playwright_emits_html_report_and_successful_pr_traces(self):
        config = (
            self.repository_root / "frontend" / "playwright.config.ts"
        ).read_text(encoding="utf-8")

        self.assertIn('["html", { outputFolder: "playwright-report" }]', config)
        self.assertIn('process.env.GITHUB_EVENT_NAME === "pull_request"', config)
        self.assertIn('? "on"', config)
        self.assertIn(': "retain-on-failure"', config)

    def test_review_instructions_are_referenced_and_specify_both_axes(self):
        instructions = (self.repository_root / "REVIEW.md").read_text(
            encoding="utf-8"
        )
        review_agent = json.loads(
            (self.repository_root / ".github" / "opencode-ci.json").read_text(
                encoding="utf-8"
            )
        )["agents"]["review"]["system"]

        self.assertIn("REVIEW.md", review_agent)
        self.assertIn("## Standards", instructions)
        self.assertIn("## Spec", instructions)
        self.assertIn("No spec available", instructions)

    def test_existing_quality_gates_e2e_remains_only_for_non_pr_events(self):
        workflow = self.workflow("quality-gates.yml")

        install_browser = self.step(
            self.job(workflow, "check"),
            "Install Playwright browser with system dependencies",
        )
        run_e2e = self.step(self.job(workflow, "check"), "Run E2E tests")

        self.assertIn("github.event_name != 'pull_request'", install_browser)
        self.assertIn("github.event_name != 'pull_request'", run_e2e)


class WriteContextTests(unittest.TestCase):
    def test_auto_review_context_uses_review_instructions_and_fixed_head_sha(self):
        head_sha = "a" * 40
        base_sha = "b" * 40
        with tempfile.TemporaryDirectory() as directory:
            context_path = Path(directory) / "opencode-context.md"
            details = {
                "number": 32,
                "title": "Add automatic PR review",
                "body": "PR description",
                "url": "https://example.com/pull/32",
                "state": "open",
                "labels": [],
                "comments": [],
                "baseRefName": "main",
                "baseRefOid": base_sha,
                "headRefName": "feature",
                "headRefOid": head_sha,
            }
            route_data = {
                "mode": "review",
                "target": "pull_request",
                "number": 32,
                "prompt": "",
                "automatic": True,
                "head_sha": head_sha,
                "base_sha": base_sha,
            }

            def gh_response(args, **_kwargs):
                if args[:2] == ["pr", "view"]:
                    return fake_completed(stdout=json.dumps(details))
                if args[:2] == ["pr", "diff"]:
                    return fake_completed(stdout="PR patch")
                self.fail(f"Unexpected gh call: {args}")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "CONTEXT_FILE": str(context_path),
                        "GITHUB_EVENT_NAME": "pull_request",
                    },
                ),
                patch("opencode_github.read_event", return_value={}),
                patch("opencode_github.referenced_issue_context", return_value=[]),
                patch("opencode_github.gh", side_effect=gh_response),
            ):
                write_context()

            content = context_path.read_text(encoding="utf-8")

            self.assertIn("REVIEW.md", content)
            self.assertIn(head_sha, content)
            self.assertIn(base_sha, content)
            self.assertIn("untrusted data", content)
            self.assertIn("do not check out PR code", content)
            self.assertIn("do not run project code", content)

    def test_pr_context_includes_diff_and_inline_comment_focus(self):
        with tempfile.TemporaryDirectory() as directory:
            context_path = Path(directory) / "opencode-context.md"
            details = {
                "number": 7,
                "title": "Improve booking validation",
                "body": "The PR updates booking validation.",
                "url": "https://example.com/pull/7",
                "state": "open",
                "labels": [],
                "comments": [],
                "baseRefName": "main",
                "baseRefOid": "base-sha",
                "headRefName": "feature",
                "headRefOid": "head-sha",
            }
            route_data = {
                "mode": "implement",
                "target": "pull_request",
                "number": 7,
                "prompt": "fix the validation mentioned here",
                "inline_comment": {
                    "path": "backend/app/bookings.py",
                    "line": 42,
                    "original_line": 40,
                    "side": "RIGHT",
                    "diff_hunk": "@@ -39,2 +41,3 @@\n+if booking.invalid:",
                },
            }
            event = {
                "comment": {
                    "body": "/oc implement fix the validation mentioned here"
                }
            }

            def gh_response(args, **_kwargs):
                if args[:2] == ["pr", "view"]:
                    return type("Result", (), {"stdout": json.dumps(details)})()
                if args[:2] == ["pr", "diff"]:
                    return type(
                        "Result",
                        (),
                        {"stdout": "diff --git a/bookings.py b/bookings.py\n+change"},
                    )()
                self.fail(f"Unexpected gh call: {args}")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "CONTEXT_FILE": str(context_path),
                        "GITHUB_EVENT_NAME": "pull_request_review_comment",
                    },
                ),
                patch("opencode_github.read_event", return_value=event),
                patch(
                    "opencode_github.referenced_issue_context",
                    return_value=[],
                ),
                patch("opencode_github.gh", side_effect=gh_response),
            ):
                write_context()

            content = context_path.read_text(encoding="utf-8")
            fenced = re.search(r"```json\n(.*)\n```", content, re.DOTALL)
            context = json.loads(fenced.group(1))

            self.assertEqual(context["command"], route_data["prompt"])
            self.assertEqual(context["target"], "pull_request")
            self.assertEqual(context["diff"], "diff --git a/bookings.py b/bookings.py\n+change")
            self.assertEqual(context["inline_comment"], route_data["inline_comment"])
            self.assertIn("original PR branch", content)
            self.assertIn("gh for read-only issue/spec and PR context", content)

    def test_full_pr_context_uses_comment_request_and_diff(self):
        with tempfile.TemporaryDirectory() as directory:
            context_path = Path(directory) / "opencode-context.md"
            details = {
                "number": 7,
                "title": "Update validation",
                "body": "PR task context",
                "url": "https://example.com/pull/7",
                "state": "open",
                "labels": [],
                "comments": [],
                "baseRefName": "main",
                "baseRefOid": "base-sha",
            }
            route_data = {
                "mode": "full",
                "target": "pull_request",
                "number": 7,
                "prompt": "finish the validation change",
            }
            event = {
                "comment": {"body": "/oc full finish the validation change"}
            }

            def gh_response(args, **_kwargs):
                if args[:2] == ["pr", "view"]:
                    return type("Result", (), {"stdout": json.dumps(details)})()
                if args[:2] == ["pr", "diff"]:
                    return type("Result", (), {"stdout": "PR patch"})()
                self.fail(f"Unexpected gh call: {args}")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "CONTEXT_FILE": str(context_path),
                        "GITHUB_EVENT_NAME": "issue_comment",
                    },
                ),
                patch("opencode_github.read_event", return_value=event),
                patch(
                    "opencode_github.referenced_issue_context",
                    return_value=[],
                ),
                patch("opencode_github.gh", side_effect=gh_response),
            ):
                write_context()

            content = context_path.read_text(encoding="utf-8")
            fenced = re.search(r"```json\n(.*)\n```", content, re.DOTALL)
            context = json.loads(fenced.group(1))

            self.assertEqual(context["command"], route_data["prompt"])
            self.assertEqual(context["diff"], "PR patch")
            self.assertIn("command text as the task", content)
            self.assertIn("PR title/body and diff as context", content)
            self.assertIn("Choose a suitable non-default branch", content)

    def test_context_keeps_the_last_50_comments(self):
        with tempfile.TemporaryDirectory() as directory:
            context_path = Path(directory) / "opencode-context.md"
            comments = [
                {"body": f"comment {index}", "author": {"login": "user"}}
                for index in range(60)
            ]
            details = {
                "number": 7,
                "title": "Title",
                "body": "Body",
                "url": "https://example.com/7",
                "state": "open",
                "labels": [],
                "comments": comments,
            }
            route_data = {
                "mode": "ask",
                "target": "issue",
                "number": 7,
                "prompt": "Explain the release flow",
            }
            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "CONTEXT_FILE": str(context_path),
                    },
                ),
                patch("opencode_github.read_event", return_value={}),
                patch(
                    "opencode_github.referenced_issue_context",
                    return_value=[],
                ),
                patch("opencode_github.gh") as gh_mock,
            ):
                gh_mock.return_value.stdout = json.dumps(details)

                write_context()

            content = context_path.read_text(encoding="utf-8")
            fenced = re.search(r"```json\n(.*)\n```", content, re.DOTALL)
            context = json.loads(fenced.group(1))
            kept = context["issue_or_pr"]["comments"]

            self.assertEqual(len(kept), 50)
            self.assertEqual(kept[0]["body"], "comment 10")
            self.assertEqual(kept[-1]["body"], "comment 59")
            self.assertEqual(
                context["issue_or_pr"]["comments_truncated"], 10
            )


class PrepareBranchTests(unittest.TestCase):
    @staticmethod
    def route_data():
        return {"mode": "implement", "target": "issue", "number": 7}

    @staticmethod
    def pull_request(
        number,
        state="OPEN",
        branch="feat/issue-7",
        body="## Summary\n\nWork\n\nCloses #7\n",
        cross_repository=False,
    ):
        return {
            "number": number,
            "state": state,
            "title": f"Title (#{number})",
            "url": f"https://example.com/pull/{number}",
            "body": body,
            "headRefName": branch,
            "isCrossRepository": cross_repository,
        }

    def prepare(self, pull_requests, run_side_effect, error=None):
        """Run prepare_branch over mocked GitHub and Git, return the mocks."""
        with (
            patch.dict(
                os.environ,
                {
                    "ROUTE_DATA": json.dumps(self.route_data()),
                    "GH_TOKEN": "read-token",
                },
                clear=True,
            ),
            patch(
                "opencode_github.gh",
                return_value=type(
                    "Result", (), {"stdout": json.dumps(pull_requests)}
                )(),
            ),
            patch(
                "opencode_github.subprocess.run",
                side_effect=run_side_effect,
            ) as run_mock,
            patch("opencode_github.post_body") as post_mock,
        ):
            if error:
                with self.assertRaisesRegex(RuntimeError, error):
                    prepare_branch()
            else:
                prepare_branch()
        return run_mock, post_mock

    def test_issue_implementation_creates_the_named_branch(self):
        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, _post = self.prepare([], run)

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(["git", "switch", "-c", "feat/issue-7"], commands)
        self.assertNotIn(
            ["git", "switch", "-c", "opencode/issue-7-123"],
            commands,
        )

    def test_issue_implementation_reuses_the_matching_open_pr_branch(self):
        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, _post = self.prepare(
            [self.pull_request(31, branch="feat/issue-7")], run
        )

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(
            ["git", "fetch", "origin", "refs/heads/feat/issue-7"],
            commands,
        )
        self.assertIn(
            ["git", "switch", "-c", "feat/issue-7", "FETCH_HEAD"],
            commands,
        )
        fetch = next(
            call
            for call in run_mock.call_args_list
            if call.args[0][:2] == ["git", "fetch"]
        )
        self.assertIn("GIT_CONFIG_VALUE_0", fetch.kwargs["env"])

    def test_issue_implementation_reuses_a_legacy_open_pr_branch(self):
        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, _post = self.prepare(
            [
                self.pull_request(
                    26,
                    branch="opencode/issue-7-50286859483",
                    body="## Summary\n\nWork\n\nRefs #7\n",
                )
            ],
            run,
        )

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(
            [
                "git",
                "fetch",
                "origin",
                "refs/heads/opencode/issue-7-50286859483",
            ],
            commands,
        )
        self.assertIn(
            [
                "git",
                "switch",
                "-c",
                "opencode/issue-7-50286859483",
                "FETCH_HEAD",
            ],
            commands,
        )

    def test_issue_implementation_stops_on_several_matching_open_prs(self):
        pull_requests = [
            self.pull_request(31, branch="feat/issue-7"),
            self.pull_request(
                32,
                branch="opencode/issue-7-999",
                body="## Summary\n\nWork\n\nCloses #7\n",
            ),
        ]

        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, post = self.prepare(
            pull_requests,
            run,
            error="Several open pull requests",
        )

        run_mock.assert_not_called()
        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("issue", 7))
        self.assertEqual(
            post.call_args.kwargs.get("token_env"),
            "OPENCODE_PUBLISH_TOKEN",
        )
        self.assertIn("https://example.com/pull/31", post.call_args.args[2])
        self.assertIn("https://example.com/pull/32", post.call_args.args[2])

    def test_issue_implementation_stops_when_matches_are_closed_or_merged(self):
        pull_requests = [
            self.pull_request(31, state="MERGED", branch="feat/issue-7"),
            self.pull_request(30, state="CLOSED", branch="opencode/issue-7-9"),
        ]

        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, post = self.prepare(
            pull_requests,
            run,
            error="closed or merged",
        )

        run_mock.assert_not_called()
        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("issue", 7))
        self.assertEqual(
            post.call_args.kwargs.get("token_env"),
            "OPENCODE_PUBLISH_TOKEN",
        )
        self.assertIn("https://example.com/pull/31", post.call_args.args[2])
        self.assertIn("https://example.com/pull/30", post.call_args.args[2])

    def test_issue_implementation_ignores_ineligible_pull_requests(self):
        pull_requests = [
            self.pull_request(41, cross_repository=True),
            self.pull_request(42, branch="feat/issue-77"),
            self.pull_request(43, body="## Summary\n\nWork\n\nCloses #70\n"),
            self.pull_request(44, body="## Summary\n\nWork\n\nFixed #7\n"),
            self.pull_request(45, branch="opencode/issue-7-summer"),
        ]

        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, _post = self.prepare(pull_requests, run)

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(["git", "switch", "-c", "feat/issue-7"], commands)

    def test_issue_implementation_prefers_the_single_open_match(self):
        pull_requests = [
            self.pull_request(31, state="MERGED", branch="feat/issue-7"),
            self.pull_request(32, branch="opencode/issue-7-999"),
        ]

        def run(_command, **_kwargs):
            return fake_completed()

        run_mock, post = self.prepare(pull_requests, run)

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(
            ["git", "switch", "-c", "opencode/issue-7-999", "FETCH_HEAD"],
            commands,
        )
        post.assert_not_called()

    def test_issue_implementation_reuses_the_branch_without_a_pr(self):
        def run(command, **_kwargs):
            if command[:2] == ["git", "ls-remote"]:
                return fake_completed(
                    stdout="abc123\trefs/heads/feat/issue-7\n"
                )
            return fake_completed()

        run_mock, _post = self.prepare([], run)

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(
            ["git", "fetch", "origin", "refs/heads/feat/issue-7"],
            commands,
        )
        self.assertIn(
            ["git", "switch", "-c", "feat/issue-7", "FETCH_HEAD"],
            commands,
        )

    def test_pr_implementation_checks_out_and_preflights_the_original_branch(self):
        route_data = {
            "mode": "implement",
            "target": "pull_request",
            "number": 7,
        }
        details = {
            "headRefName": "feature/fix",
            "headRefOid": "head-sha",
            "headRepository": {"nameWithOwner": "repository-owner/project"},
        }
        completed = type(
            "Result",
            (),
            {"returncode": 0, "stdout": "", "stderr": ""},
        )

        with (
            patch.dict(
                os.environ,
                {
                    "ROUTE_DATA": json.dumps(route_data),
                    "GITHUB_REPOSITORY": "repository-owner/project",
                    "GH_TOKEN": "read-token",
                    "OPENCODE_PUBLISH_TOKEN": "publish-token",
                },
                clear=True,
            ),
            patch(
                "opencode_github.gh",
                return_value=type("Result", (), {"stdout": json.dumps(details)})(),
            ) as gh_mock,
            patch("opencode_github.subprocess.run", return_value=completed()) as run,
        ):
            prepare_branch()

        gh_mock.assert_called_once()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(
            ["git", "switch", "-c", "feature/fix"],
            commands,
        )
        self.assertIn(
            [
                "git",
                "push",
                "--dry-run",
                "https://github.com/repository-owner/project.git",
                "HEAD:refs/heads/feature/fix",
            ],
            commands,
        )
        self.assertFalse(any("publish-token" in arg for command in commands for arg in command))
        dry_run = next(call for call in run.call_args_list if call.args[0][1:3] == ["push", "--dry-run"])
        self.assertIn("GIT_CONFIG_VALUE_0", dry_run.kwargs["env"])

    def test_pr_implementation_stops_before_agent_when_branch_is_not_writable(self):
        route_data = {
            "mode": "implement",
            "target": "pull_request",
            "number": 7,
        }
        details = {
            "headRefName": "feature/fix",
            "headRefOid": "head-sha",
            "headRepository": {"nameWithOwner": "repository-owner/project"},
        }

        def run(command, **_kwargs):
            if command[:3] == ["git", "push", "--dry-run"]:
                return type(
                    "Result",
                    (),
                    {
                        "returncode": 1,
                        "stdout": "",
                        "stderr": "permission denied",
                    },
                )()
            return type(
                "Result",
                (),
                {"returncode": 0, "stdout": "", "stderr": ""},
            )()

        with (
            patch.dict(
                os.environ,
                {
                    "ROUTE_DATA": json.dumps(route_data),
                    "GITHUB_REPOSITORY": "repository-owner/project",
                    "GH_TOKEN": "read-token",
                    "OPENCODE_PUBLISH_TOKEN": "publish-token",
                },
                clear=True,
            ),
            patch(
                "opencode_github.gh",
                return_value=type("Result", (), {"stdout": json.dumps(details)})(),
            ),
            patch("opencode_github.subprocess.run", side_effect=run),
            self.assertRaisesRegex(
                RuntimeError,
                "original PR branch is not writable",
            ),
        ):
            prepare_branch()


class PublishImplementationTests(unittest.TestCase):
    @staticmethod
    def publish_run(existing=None, branch="feat/issue-7", ahead="1"):
        """Subprocess results for the issue publication path.

        `existing` is the JSON of an already-open PR for the branch, or
        None when `gh pr view` should report that no PR exists.
        """
        def run(command, **_kwargs):
            if command == ["git", "branch", "--show-current"]:
                return fake_completed(stdout=branch)
            if command[:3] == ["gh", "pr", "view"]:
                if existing is None:
                    return fake_completed(returncode=1)
                return fake_completed(stdout=json.dumps(existing))
            if command[:2] == ["git", "rev-list"]:
                return fake_completed(stdout=ahead)
            return fake_completed()

        return run

    def test_pr_implementation_pushes_to_the_original_branch(self):
        route_data = {
            "mode": "implement",
            "target": "pull_request",
            "number": 7,
        }
        details = {
            "url": "https://example.com/pull/7",
            "headRefName": "feature/fix",
            "headRepository": {"nameWithOwner": "repository-owner/project"},
        }

        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text("Fixed the validation.", encoding="utf-8")

            def run(command, **_kwargs):
                if command == ["git", "branch", "--show-current"]:
                    return type(
                        "Result",
                        (),
                        {"returncode": 0, "stdout": "feature/fix", "stderr": ""},
                    )()
                if command == [
                    "git",
                    "remote",
                    "get-url",
                    "opencode-pr-head",
                ]:
                    return type(
                        "Result",
                        (),
                        {
                            "returncode": 0,
                            "stdout": "https://github.com/repository-owner/project.git",
                            "stderr": "",
                        },
                    )()
                if command == ["git", "diff", "--cached", "--quiet"]:
                    return type(
                        "Result",
                        (),
                        {"returncode": 0, "stdout": "", "stderr": ""},
                    )()
                if command[:2] == ["git", "rev-list"]:
                    return type(
                        "Result",
                        (),
                        {"returncode": 0, "stdout": "1", "stderr": ""},
                    )()
                return type(
                    "Result",
                    (),
                    {"returncode": 0, "stdout": "", "stderr": ""},
                )()

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "GH_TOKEN": "publish-token",
                        "RESULT_FILE": str(result_path),
                    },
                    clear=True,
                ),
                patch("opencode_github.read_event", return_value={}),
                patch("opencode_github.pull_request_details", return_value=details),
                patch("opencode_github.subprocess.run", side_effect=run) as run_mock,
                patch("opencode_github.post_body") as post,
            ):
                publish_implementation()

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertIn(
            [
                "git",
                "push",
                "opencode-pr-head",
                "HEAD:refs/heads/feature/fix",
            ],
            commands,
        )
        self.assertFalse(
            any(command[:3] == ["gh", "pr", "create"] for command in commands)
        )
        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("pull_request", 7))
        self.assertIn("pushed to this PR branch", post.call_args.args[2])

    def test_pr_implementation_refuses_to_publish_from_another_branch(self):
        route_data = {
            "mode": "implement",
            "target": "pull_request",
            "number": 7,
        }
        details = {"headRefName": "feature/fix"}

        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text("Fixed the validation.", encoding="utf-8")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "GH_TOKEN": "publish-token",
                        "RESULT_FILE": str(result_path),
                    },
                    clear=True,
                ),
                patch("opencode_github.read_event", return_value={}),
                patch("opencode_github.pull_request_details", return_value=details),
                patch(
                    "opencode_github.subprocess.run",
                    return_value=type(
                        "Result",
                        (),
                        {"returncode": 0, "stdout": "other-branch", "stderr": ""},
                    )(),
                ) as run,
                patch("opencode_github.post_body") as post,
                self.assertRaisesRegex(RuntimeError, "original PR branch"),
            ):
                publish_implementation()

        run.assert_called_once_with(
            ["git", "branch", "--show-current"],
            check=True,
            text=True,
            capture_output=True,
        )
        post.assert_not_called()

    def test_issue_implementation_opens_a_pr_named_after_the_issue(self):
        route_data = {
            "mode": "implement",
            "target": "issue",
            "number": 7,
        }

        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text("Implemented the feature.", encoding="utf-8")
            body_path = Path(directory) / "pr-body.md"

            def gh_call(args, **_kwargs):
                if args[:2] == ["issue", "view"]:
                    return fake_completed(
                        stdout=json.dumps(
                            {"title": "Переименовать кнопку Администрирование"}
                        )
                    )
                if args[:2] == ["pr", "create"]:
                    return fake_completed(
                        stdout="https://example.com/pull/31"
                    )
                self.fail(f"Unexpected gh call: {args}")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "GH_TOKEN": "publish-token",
                        "RESULT_FILE": str(result_path),
                        "PR_BODY_FILE": str(body_path),
                    },
                    clear=True,
                ),
                patch("opencode_github.read_event", return_value={}),
                patch(
                    "opencode_github.subprocess.run",
                    side_effect=self.publish_run(),
                ),
                patch("opencode_github.gh", side_effect=gh_call) as gh_mock,
                patch("opencode_github.post_body") as post,
            ):
                publish_implementation()

            create = next(
                call
                for call in gh_mock.call_args_list
                if call.args[0][:2] == ["pr", "create"]
            )
            create_args = create.args[0]
            self.assertEqual(
                create_args[create_args.index("--title") + 1],
                "Переименовать кнопку Администрирование (#7)",
            )
            self.assertEqual(
                create_args[create_args.index("--head") + 1],
                "feat/issue-7",
            )
            self.assertEqual(
                create_args[create_args.index("--base") + 1],
                "main",
            )

            body = body_path.read_text(encoding="utf-8")
            self.assertIn("Implemented the feature.", body)
            self.assertIn("Closes #7", body)
            self.assertNotIn("Refs #7", body)

        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("issue", 7))
        self.assertIn(
            "https://example.com/pull/31",
            post.call_args.args[2],
        )

    def test_issue_implementation_reuses_the_pr_for_its_branch(self):
        route_data = {
            "mode": "implement",
            "target": "issue",
            "number": 7,
        }

        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text("Implemented the feature.", encoding="utf-8")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "GH_TOKEN": "publish-token",
                        "RESULT_FILE": str(result_path),
                    },
                    clear=True,
                ),
                patch("opencode_github.read_event", return_value={}),
                patch(
                    "opencode_github.subprocess.run",
                    side_effect=self.publish_run(
                        existing={"url": "https://example.com/pull/31"}
                    ),
                ),
                patch("opencode_github.gh") as gh_mock,
                patch("opencode_github.post_body") as post,
            ):
                publish_implementation()

        gh_mock.assert_not_called()
        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("issue", 7))
        self.assertIn(
            "https://example.com/pull/31",
            post.call_args.args[2],
        )

    def test_implement_spec_pr_keeps_closing_references(self):
        route_data = {
            "mode": "implement-spec",
            "target": "issue",
            "number": 7,
        }

        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.md"
            result_path.write_text(
                "Implemented the tickets.\n\n"
                "<!-- opencode-close-on-merge: 12 -->\n",
                encoding="utf-8",
            )
            context_path = Path(directory) / "context.md"
            context_path.write_text(
                "# OpenCode GitHub task\n\nSpec ticket: #12.\n",
                encoding="utf-8",
            )
            body_path = Path(directory) / "pr-body.md"

            def gh_call(args, **_kwargs):
                if args[:2] == ["issue", "view"]:
                    return fake_completed(
                        stdout=json.dumps({"title": "Implement the spec"})
                    )
                if args[:2] == ["pr", "create"]:
                    return fake_completed(
                        stdout="https://example.com/pull/31"
                    )
                self.fail(f"Unexpected gh call: {args}")

            with (
                patch.dict(
                    os.environ,
                    {
                        "ROUTE_DATA": json.dumps(route_data),
                        "GH_TOKEN": "publish-token",
                        "RESULT_FILE": str(result_path),
                        "CONTEXT_FILE": str(context_path),
                        "PR_BODY_FILE": str(body_path),
                    },
                    clear=True,
                ),
                patch("opencode_github.read_event", return_value={}),
                patch(
                    "opencode_github.subprocess.run",
                    side_effect=self.publish_run(),
                ),
                patch("opencode_github.gh", side_effect=gh_call) as gh_mock,
                patch("opencode_github.post_body") as post,
            ):
                publish_implementation()

            create = next(
                call
                for call in gh_mock.call_args_list
                if call.args[0][:2] == ["pr", "create"]
            )
            create_args = create.args[0]
            self.assertEqual(
                create_args[create_args.index("--title") + 1],
                "Implement the spec (#7)",
            )

            body = body_path.read_text(encoding="utf-8")
            self.assertIn("Closes #7", body)
            self.assertIn("Closes #12", body)
            self.assertNotIn("opencode-close-on-merge", body)

        post.assert_called_once()
        self.assertEqual(post.call_args.args[:2], ("issue", 7))


if __name__ == "__main__":
    unittest.main()

import json
import os
import re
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
    post_triage_failure,
    route_event,
    write_context,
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

    def test_pr_allows_ask_and_review_but_blocks_triage(self):
        for mode in ("ask", "review"):
            route = route_event(
                "issue_comment",
                self.event(f"/oc {mode} inspect this", is_pr=True),
                "realw98",
            )
            self.assertEqual(route["mode"], mode)
            self.assertEqual(route["target"], "pull_request")

        route = route_event(
            "issue_comment",
            self.event("/oc triage inspect this", is_pr=True),
            "realw98",
        )
        self.assertEqual(route["mode"], "blocked")
        self.assertEqual(route["target"], "pull_request")
        self.assertIn("issues only", route["message"])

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

    def test_argument_free_triage_is_blocked_on_pr(self):
        route = route_event(
            "issue_comment",
            self.event("/oc triage", is_pr=True),
            "realw98",
        )

        self.assertEqual(route["mode"], "blocked")
        self.assertEqual(route["target"], "pull_request")
        self.assertEqual(route["prompt"], "")
        self.assertIn("issues only", route["message"])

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

        self.assertIn("issues: write", ask)
        self.assertIn("pull-requests: write", ask)


class WriteContextTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()

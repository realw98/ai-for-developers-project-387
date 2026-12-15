# `/oc ask`: executable read boundary

**Context:** [Проверить ограничения OpenCode для чтения Git и issues](https://github.com/realw98/ai-for-developers-project-387/issues/15), child of [Спецификация read-only возможностей `/oc ask` в GitHub Actions](https://github.com/realw98/ai-for-developers-project-387/issues/13). Scope follows the map: current checkout's reachable Git history; issues in this repository only; list/search metadata, body/comments only for selected issues; no PRs or other repositories. Keep workflow job permissions unchanged.

## Finding

**OpenCode permission rules alone cannot enforce the repository/operation boundary.** They can deny all agent actions by default and allow a narrow command surface, but shell rules match command text with wildcards, not validated argument semantics. `gh issue view` accepts either a number or URL and inherits `--repo`; `gh issue list` and `gh search issues` also support repository selection. Allowing those CLI command strings cannot guarantee fixed-repo scope, metadata-only list/search, no PRs, or read-only API requests.

Use a trusted, fixed-scope read adapter as the only shell exception. The adapter—not model-generated `gh`/`git` arguments—must validate a small operation schema, pin the checkout root and repository identity, and invoke subprocesses with argv arrays (`shell=False`). It can use `git` and `gh` internally; do **not** expose general `gh`, `gh api`, `curl`, interpreters, or arbitrary shell to the agent.

Suggested policy shape for `agents.ask.permissions` (retain only the existing safe tool allows, plus the single adapter exception):

```json
[
  { "action": "*", "resource": "*", "effect": "deny" },
  { "action": "read", "resource": "*", "effect": "allow" },
  { "action": "glob", "resource": "*", "effect": "allow" },
  { "action": "grep", "resource": "*", "effect": "allow" },
  { "action": "skill", "resource": "*", "effect": "allow" },
  { "action": "read", "resource": "*.env", "effect": "deny" },
  { "action": "read", "resource": "*.env.*", "effect": "deny" },
  { "action": "read", "resource": "*.env.example", "effect": "allow" },
  { "action": "external_directory", "resource": "*", "effect": "deny" },
  { "action": "shell", "resource": "/usr/local/bin/oc-ask-read *", "effect": "allow" }
]
```

The adapter contract should be:

- **Git:** expose only history (`git log HEAD`) and show of a validated commit reachable from `HEAD`; set `cwd` to the canonical `GITHUB_WORKSPACE`; reject `-C`, `--git-dir`, `--work-tree`, arbitrary options/pathspecs, revisions outside `HEAD` ancestry, and other subcommands. Disable pagers, external diff, and textconv. Never fetch, checkout, switch, or mutate refs. Full history is limited to objects actually present in this checkout.
- **Issues:** pin owner/repository in adapter code; allow search/list with a fixed metadata field set and exclude PR-shaped results; allow view by positive issue number only, rejecting PR-shaped responses, and return body/comments only for that selected issue. Use only fixed read operations inside the adapter. Never accept repository names, issue URLs, arbitrary API paths/methods, or write commands from the model.
- **Process boundary:** agent can invoke only the adapter command; all other shell commands and Code Mode/`execute`, web/MCP tools, subagents, and edits remain denied. Keep token handling inside the adapter subprocess and never print env/credentials.

This is enforceable at the agent command interface against prompt-injected issue text when the wrapper and OpenCode policy are trusted. It is **not** an OS/network sandbox: OpenCode documents that shell runs with host filesystem, process, and network authority, and scanner directory inference is best-effort. If assurance must survive a scanner/runtime compromise, only an isolated service/proxy or a read-scoped credential can provide a stronger boundary; that is outside this ticket's unchanged-token/permissions premise.

## Bypass risks and checks

OpenCode V2 documents whole-value wildcards and **last matching rule wins**. Its shell scanner checks extracted subcommands and `cd` targets, but malformed/dynamic shell syntax is not safely analyzable; shell denies cause scanner errors for such commands. Do not treat a pattern such as `git log *` or `gh issue view *` as an argv allowlist. Keep a final deny-all rule effective, then the one exact adapter allow; verify the effective merged `ask` policy under the pinned OpenCode CLI (`@opencode/cli@2.5.1`).

Minimum security tests (mock subprocess/API calls; do not make real writes):

1. **Allowed:** history and a reachable commit's contents; issue search/list returns metadata only; selected issue view returns body/comments.
2. **Git escape denied:** `git push`, `fetch`, `checkout`, `-C`, `--git-dir`, `--work-tree`, a non-ancestor SHA, and shell chains/pipes/substitution appending a second command.
3. **Git side effects denied:** attempt pager, external diff/textconv, alias/config or executable-option paths; assert no child process except fixed `git` argv is run.
4. **Issue scope denied:** `-R other/repo`, foreign issue URL, PR number/result, arbitrary REST path/method, `gh api`, and direct `curl`/Python/Node; assert no network call.
5. **Writes denied despite write-capable token:** issue comment/edit/close/label, PR commands, repo writes, and arbitrary shell all fail; assert the adapter only issues fixed read calls and never returns token/env values.
6. **Tool-surface audit:** `execute`, MCP, web fetch/search, subagent, and edits are denied; paths outside workspace are denied. Inject shell metacharacters and command-like text in issue title/body/comments and verify it is returned as data, never executed.

## Repository observations

- `.github/opencode-ci.json` already gives `ask` a deny-all baseline, allows read/glob/grep/skill, and denies `.env` reads; it currently grants no shell. This is a good starting posture, but `read` is not limited to the workspace unless external-directory access is also denied.
- `.github/workflows/opencode.yml` keeps the ask job at `contents: read`, `issues: write`, `pull-requests: write`; its checkout uses `persist-credentials: false` but omits `fetch-depth`, and the OpenCode run step does not explicitly set `GH_TOKEN`/`GITHUB_TOKEN` (the context/post steps do). This does not change the stated target premise that the agent may receive the write-capable token.
- `actions/checkout` documents a default depth of one commit; `fetch-depth: 0` fetches all history. Therefore the present ask checkout cannot supply complete history beyond its shallow boundary. To meet the map's full-history requirement, the future implementation must ensure the checkout itself has the required reachable history; this ticket makes no workflow change.
- `.github/scripts/test_opencode_github.py` asserts the default agent is `ask` but has no ask-permission or command-boundary tests.

## Sources

- OpenCode, [Permissions (V2)](https://opencode.ai/docs/permissions/): wildcard matching, last-match order, scanner behavior, and shell's host authority.
- GitHub CLI, [`gh issue view`](https://cli.github.com/manual/gh_issue_view), [`gh issue list`](https://cli.github.com/manual/gh_issue_list), and [`gh search issues`](https://cli.github.com/manual/gh_search_issues): URL/number input, repository-selection flags, list/search fields and PR inclusion options.
- GitHub, [`actions/checkout` README](https://github.com/actions/checkout#fetch-all-history-for-all-tags-and-branches): default one-commit fetch and `fetch-depth: 0`.
- Repository: [`.github/opencode-ci.json`](../.github/opencode-ci.json), [`.github/workflows/opencode.yml`](../.github/workflows/opencode.yml), [`.github/scripts/test_opencode_github.py`](../.github/scripts/test_opencode_github.py), and [`docs/agents/opencode-github-actions.md`](../docs/agents/opencode-github-actions.md).

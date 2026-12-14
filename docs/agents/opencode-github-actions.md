# OpenCode in GitHub Actions

The `opencode.yml` workflow handles owner-issued commands in top-level issue and
pull request conversation comments. Inline review comments are not command
triggers. Only comments authored by the repository owner are accepted.

## Setup

Add the OpenCode pay-as-you-go key as the repository Actions secret
`OPENCODE_API_KEY`. The workflow uses the pinned OpenCode CLI and the model
configured in `.github/opencode-ci.json`; implementation agents can have their
own model override there. The root `opencode.json` keeps only the local Render
MCP configuration; Actions selects the CI config through `OPENCODE_CONFIG` and
disables Render with an inline override, regardless of whether a
`RENDER_API_KEY` is configured. Project `AGENTS.md` discovery remains enabled
for CI.

For PR creation with `GITHUB_TOKEN`, enable **Settings → Actions → General →
Workflow permissions → Allow GitHub Actions to create and approve pull
requests**. GitHub couples PR creation and approval in this setting; the agent
instructions prohibit approvals and auto-merge.

## Commands

Use `/opencode` or `/oc` at the start of a comment:

| Form | Behaviour |
| --- | --- |
| `/oc ask <request>` | Read-only response |
| `/oc triage [request]` | Recommend category/state for the current issue or PR; await an explicit confirmation |
| `/oc triage apply bug needs-info` | Apply the named, allowlisted triage labels |
| `/oc implement [request]` | Implement the current issue on a new branch and open a PR |
| `/oc implement-spec [request]` | Implement the referenced spec/tickets and add closing references to the PR |
| `/oc review [request]` | Read-only two-axis review: the current PR diff against its target branch, or a fixed point named in the request |
| `/oc full <request>` | Full owner-authorized mode |

Any installed repository skill can be named in the request. The selected mode
still controls its permissions. `triage`, `implement`, `implement-spec`, and
`review` run without a request and use the current issue or PR context: extra
text adds focus or preferences, it never replaces that context, and for a PR
review it never changes the comparison point with the target branch. The
exception is `/oc review` on a plain issue: without a request there is no PR
diff to compare, so it receives usage guidance instead; with a request, the
request names the fixed point and diff target to review against. A bare `/oc`,
`/oc ask`, or `/oc full` without a request also receives usage guidance. The
`implement` and `implement-spec` modes are intentionally disabled from PR
comments; PR branches are untrusted input and the model key is available to the
agent process. Use an issue comment for implementation. Without a mode keyword,
the read-only `ask` agent is used.

Automatic triage runs on newly opened and reopened issues. It applies one
category label and one state label, preserves unrelated labels, and posts
comments only when the triage outcome needs a note or an agent brief. Every
triage comment starts with the repository's AI-generated disclaimer. An issue
with a state label is left alone on `opened`; `reopened` issues are re-evaluated.
The workflow never closes or assigns issues during triage.

For `implement-spec`, tickets are referenced with `Closes #...` in the PR body
and close when the PR is merged, following `git-workflow.md`.

## Permissions and limitations

Read-only and triage/review agents do not receive `GITHUB_TOKEN`; workflow
steps perform their limited comments/label actions. The implementation adapters
publish branches and PRs after the agent finishes. Only `/oc full` receives
repository-scoped `contents`, `issues`, and `pull-requests` write permissions so
installed tracker skills can operate.

`GITHUB_TOKEN`-created PRs require a maintainer to approve their CI runs. The
default branch currently has no branch protection or rulesets, so the full
mode's instruction not to push directly to the default branch or merge without
explicit owner approval is best-effort, not a GitHub-enforced restriction.

The OpenCode API key is present in implementation-agent processes that can run
shell commands. Issue text is untrusted input; malicious instructions could
attempt to expose that key. The owner-only trigger and prompt instructions
reduce but do not eliminate this risk.

The workflow cannot push changes to a PR branch in a fork. Implementation
modes are blocked on PR comments; if that policy changes, a fork PR must be
handled without writing to the fork.

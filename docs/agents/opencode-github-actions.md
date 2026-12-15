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

Add a fine-grained PAT as the repository Actions secret
`OPENCODE_PUBLISH_TOKEN`. Restrict it to this repository and grant `Contents:
write` and `Pull requests: write` for branch pushes and PR creation. Do not
grant `Workflows: write`; changes to `.github/workflows/` need a maintainer to
publish them. Set an expiration date and rotate the token before it expires.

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
with a state label is left alone on `opened`; on `reopened`, triage is
re-evaluated and existing category/state labels are replaced while unrelated
labels are preserved.
The workflow never closes or assigns issues during triage.

For `implement-spec`, tickets are referenced with `Closes #...` in the PR body
and close when the PR is merged, following `git-workflow.md`.

## Authorization and publication

`GITHUB_TOKEN` is the repository-scoped token provided by GitHub Actions.
`GH_TOKEN` is an environment variable that the `gh` CLI reads for
authentication; when both are set, `gh` uses `GH_TOKEN` first. Workflow
adapters use `GITHUB_TOKEN` for their limited comments and label changes.
`OPENCODE_PUBLISH_TOKEN` is used for branch pushes and PR creation so those
events can start other workflows automatically.

The agents have different authority:

- `ask`, `triage`, and `review` do not receive GitHub credentials. Workflow
  steps perform their limited comments and label operations.
- `implement` and `implement-spec` do not receive GitHub credentials. After
  local checks, the workflow adapter pushes the branch and creates the PR with
  `OPENCODE_PUBLISH_TOKEN`; it posts the completion comment with
  `GITHUB_TOKEN`.
- `full` works independently. It receives both `GITHUB_TOKEN` for its
  owner-authorized GitHub operations and `OPENCODE_PUBLISH_TOKEN` for publishing.
  It commits, pushes, creates the PR, and posts its completion comment itself;
  no post-run publication adapter runs for this mode. For push and PR creation,
  its instructions require a command-scoped `GH_TOKEN` set to
  `OPENCODE_PUBLISH_TOKEN`. For other GitHub operations it uses `GITHUB_TOKEN`.
  The workflow still runs `make check` after the agent when it detects changes.

The `full` process can run shell commands, so its access to
`OPENCODE_PUBLISH_TOKEN` is not technically restricted to publication. The
instruction to use the PAT only for branch pushes and PR creation is
best-effort. Treat issue content as untrusted input.

Because PRs are created with a PAT, their `opened` and `synchronize` events can
start CI without the approval required for PRs created with `GITHUB_TOKEN`.
The default branch currently has no branch protection or rulesets, so the
`full` agent's instruction not to push directly to the default branch or merge
without explicit owner approval is best-effort, not a GitHub-enforced
restriction.

The OpenCode API key is present in implementation-agent processes that can run
shell commands. The publish PAT is additionally present in the `full` agent
process. Issue text is untrusted input; malicious instructions could attempt to
expose either key. The owner-only trigger and prompt instructions reduce but do
not eliminate this risk.

The workflow cannot push changes to a PR branch in a fork. Implementation
modes are blocked on PR comments; if that policy changes, a fork PR must be
handled without writing to the fork.

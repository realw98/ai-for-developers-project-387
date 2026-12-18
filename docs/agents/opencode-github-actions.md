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
| `/oc ask <request>` | Read-only response; may inspect Git history and this repository's issues and PRs |
| `/oc triage [request]` | Classify the current issue and immediately apply the category/state labels |
| `/oc implement [request]` | Implement the current issue on a new branch and open a PR |
| `/oc implement-spec [request]` | Implement the referenced spec/tickets and add closing references to the PR |
| `/oc review [request]` | Read-only two-axis review: the current PR diff against its target branch, or a fixed point named in the request |
| `/oc full <request>` | Full owner-authorized mode |

Any installed repository skill can be named in the request. The selected mode
still controls its permissions. `triage`, `implement`, and `implement-spec`
run without a request and use the current issue context; `review` uses the
current PR context. Extra text adds focus or preferences, it never replaces
that context, and for a PR review it never changes the comparison point with
the target branch. Triage is issue-only; a PR comment receives a short
explanation instead. The exception is `/oc review` on a plain issue: without a
request there is no PR diff to compare, so it receives usage guidance instead;
with a request, the request names the fixed point and diff target to review
against. A bare `/oc`, `/oc ask`, or `/oc full` without a request also receives
usage guidance. The `implement` and `implement-spec` modes are intentionally
disabled from PR comments; PR branches are untrusted input and the model key is
available to the agent process. Use an issue comment for implementation.
Without a mode keyword, the read-only `ask` agent is used.

Manual `/oc triage` applies one category label and one state label immediately,
replacing existing triage labels while preserving unrelated labels. It posts
an optional triage comment only when the agent returns one. The former
`/oc triage apply` confirmation step is no longer used.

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

## Read-only shell access for `ask`

The `ask` agent can run a small, agreed set of read-oriented commands through
the shell tool:

- Git: `git log`, `git show`, `git diff`.
- GitHub CLI: `gh issue view`, `gh issue list`, `gh pr view`, `gh pr list`,
  `gh pr diff`, `gh repo view`.

The ask checkout fetches the Git history reachable from it (`fetch-depth: 0`),
so the agent can read the commit history and show the contents of selected
commits. It cannot fetch, check out, switch, or change refs: Git write
commands stay denied, as do `gh api`, `gh search`, `gh auth`, `gh config`,
arbitrary shell commands, other executables, and all file edits. Every other
tool and action keeps the deny-all baseline.

The OpenCode step receives `GITHUB_TOKEN` (the job token, which has
`issues: write` and `pull-requests: write`) and `GH_REPO` pointing at the
current repository, but never `OPENCODE_PUBLISH_TOKEN`. `gh` commands therefore
target the current repository by default and can read issues and pull requests
beyond the current thread. Read-only behaviour is enforced by the command
allowlist, not by the token's scope, so it is best-effort: the token itself
could perform GitHub writes if a command escaped the pattern rules.

Known dangerous arguments are denied by additional pattern rules: Git output
flags that write files (`--output`), external diff and text conversion
handlers (`--ext-diff`, `--textconv`), arbitrary
file reads outside the repository (`git diff --no-index`), pre-subcommand Git
boundary options (`git -c`, `git -C`, `--git-dir`, `--work-tree`), `gh pr
diff --allow-escape-sequences`, and GitHub
repository overrides (`--repo`, `-R`) or external issue/PR URLs and repository
arguments. A belt-and-suspenders rule also denies `--pager`-style arguments;
the real pager control is `GIT_PAGER=cat`, and the pre-subcommand
`--no-pager`/`--paginate` forms stay outside the allowlist. `git show
<commit>:<path>` is denied for `.env`-style paths, mirroring the read tool's
deny with `.env.example` still allowed; path-based disclosure through `git
log`/`git diff` arguments remains covered only by the general caveats below
and by the secret scanning in `make check`. OpenCode
permission rules match
command patterns, not a validated argument list, so these denials are
best-effort too: they are not OS-level isolation and do not check every
argument. External diff and textconv drivers are additionally not configured in
the checkout, because the runner-side Git configuration is owned by the
workflow, not by repository content. `GH_REPO` is not a strict boundary
either: explicit arguments or URLs that slip past the pattern rules could
address another repository, and public data of other repositories can be
readable without any token.

The allowlist and the dangerous-argument denials are covered by tests in
`.github/scripts/test_opencode_github.py`. The tests model OpenCode's
documented pattern matching (whole-value wildcards, last matching rule wins,
a ` *` pattern also matching the bare command); they assert the intended
surface and do not claim a guarantee against pattern bypass.

In the prepared issue/PR context, the workflow keeps the last 50 conversation
comments instead of 30. Pagination and total context size control are out of
scope.

## Authorization and publication

`GITHUB_TOKEN` is the repository-scoped token provided by GitHub Actions.
`GH_TOKEN` is an environment variable that the `gh` CLI reads for
authentication; when both are set, `gh` uses `GH_TOKEN` first, and when only
`GITHUB_TOKEN` is set, `gh` uses that token instead. The ask agent relies on
the second form. Workflow
adapters use `GITHUB_TOKEN` for their limited comments and label changes.
`OPENCODE_PUBLISH_TOKEN` is used for branch pushes and PR creation so those
events can start other workflows automatically.

The agents have different authority:

- `triage` and `review` do not receive GitHub credentials. Workflow steps
  perform their limited comments and label operations.
- `ask` receives `GITHUB_TOKEN` and `GH_REPO` so its allowlisted read-only
  `git`/`gh` commands can work; it never receives `OPENCODE_PUBLISH_TOKEN`.
  Workflow steps still post its comment. Its read-only behaviour is a
  best-effort command allowlist, not a token restriction; see
  "Read-only shell access for `ask`".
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
shell commands, and in the `ask` agent process behind its narrow read-only
command allowlist. The publish PAT is additionally present in the `full` agent
process. Issue text is untrusted input; malicious instructions could attempt to
expose either key. The owner-only trigger and prompt instructions reduce but do
not eliminate this risk.

The workflow cannot push changes to a PR branch in a fork. Implementation
modes are blocked on PR comments; if that policy changes, a fork PR must be
handled without writing to the fork.

# OpenCode in GitHub Actions

The `opencode.yml` workflow handles owner-issued commands in top-level issue
and pull request conversation comments, and in inline PR review comments.
Only comments authored by the repository owner are accepted. `/oc full` and
`/oc implement` are additionally limited to PRs authored by the repository
owner.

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
write`, `Issues: write`, and `Pull requests: write` for branch pushes, PR
creation, and completion comments. Do not grant `Workflows: write`; changes to
`.github/workflows/` need a maintainer to publish them. Set an expiration date
and rotate the token before it expires.

## Automatic PR review

`auto-review.yml` reviews same-repository PRs on `opened`, `synchronize`,
`reopened`, and `ready_for_review`; draft PRs are skipped until ready. Fork PRs
do not call the model. The review uses the trusted default-branch checkout for
the controller, `.github/opencode-ci.json`, and `REVIEW.md`; the PR diff is
passed as untrusted context, and PR code is not checked out or run in the
review job. Results update one bot comment containing the reviewed head SHA.
Outdated heads are rejected before the model call and again before publication.

**Accepted security trade-off:** this uses `pull_request`, not
`pull_request_target`. For a same-repository PR, the workflow definition comes
from the PR merge commit and can access `OPENCODE_API_KEY`. A changed workflow
could therefore expose that secret. This is intentionally weaker than the
trusted-workflow boundary used by `/oc review`; do not describe it as an
equivalent sandbox. Fork PRs are excluded from model review.

## Commands

Use `/opencode` or `/oc` at the start of a comment:

| Form | Behaviour |
| --- | --- |
| `/oc ask <request>` | Read-only response; may inspect Git history and this repository's issues and PRs |
| `/oc triage [request]` | Classify the current issue and immediately apply the category/state labels |
| `/oc implement [request]` | On an issue, implement on the prepared `feat/issue-<N>` branch and open or reuse a PR; on an owner-authored PR, implement directly on its source branch |
| `/oc implement-spec [request]` | Implement the referenced spec/tickets and add closing references to the PR |
| `/oc review [request]` | Read-only two-axis review: the current PR diff against its target branch, or a fixed point named in the request |
| `/oc full <request>` | Full owner-authorized mode; on a PR, uses the request with PR and diff context |

Any installed repository skill can be named in the request. The selected mode
still controls its permissions. `triage`, `implement`, and `implement-spec`
run without a request and use the current issue context; `review` uses the
current PR context. For `implement`, an issue request uses the workflow-prepared
issue branch; a PR request uses the original PR source branch and is not
started if the workflow cannot verify write access. For PR comments, `/oc full`
uses the request as the task and PR title, body, and diff as context. An inline
review comment additionally focuses the request on its file, line or range,
side, and diff hunk. `/oc full` chooses its own non-default branch; the workflow does not
pre-create one. Extra text adds focus or preferences; it does not replace the
issue/PR context. Triage is issue-only; a PR comment receives a short
explanation instead. `/oc implement-spec` remains issue-only. The exception is
`/oc review` on a plain issue: without a request there is no PR diff to compare,
so it receives usage guidance instead; with a request, the request names the
fixed point and diff target to review against. A bare `/oc`, `/oc ask`, or
`/oc full` without a request also receives usage guidance. Without a mode
keyword, the read-only `ask` agent is used.

## PR agent budget

Each PR has a shared limit of five OpenCode Actions attempts. The budget counts
owner-issued `/oc` runs in `opencode.yml` and eligible automatic reviews in
`auto-review.yml`; the current attempt is included. Failures, cancellations,
and reruns count, and attempts beyond five stop before a model call. A workflow
rechecks immediately before invoking the model so rerunning a job cannot bypass
admission. `opencode.yml` and `auto-review.yml` share one per-PR concurrency
group so simultaneous manual and automatic requests cannot both pass admission
against the same remaining attempt.

For manual commands, the marker is based on the exact repository owner and
command prefix, not on the final route decision. Thus help, malformed commands,
and PR-blocked modes with a recognized prefix can consume an attempt even when
no model runs. Automatic review markers are restricted to same-repository,
non-draft PR events. The command alias must begin at the first character;
leading whitespace is not accepted. Issue-targeted agent runs are outside the
PR budget.

Budget history starts when this policy is deployed; older unmarked runs are
not backfilled. If Actions history cannot be read completely, the workflow
fails closed with reason `budget_check_failed` and does not call the model.
The guarantee depends on retained Actions history; deleted or expired runs
cannot be recovered. An exhausted budget produces a PR comment with status
“нужен человек”, reason `limit_exhausted`, the current PR head SHA, and links
to the last admitted and refused run attempts.

Inline review comments accept `/oc ask`, `/oc full`, and `/oc implement`, as
well as a plain `/oc <request>` prompt (which defaults to `ask`). The commenter
must be the repository owner; `ask` can run on a PR by any author, while
`full` and `implement` still require an owner-authored PR. Other modes are
ignored. Reviews submitted as a single review body are not command triggers.
Responses reply in the same inline review thread, including when the command
was added as a reply in that thread. If GitHub cannot accept the thread reply,
the response is posted in the PR conversation with a notice.

For inline commands, `ask` responses and `implement` completion/failure
messages are posted by the workflow adapter. `full` posts its own successful
response; a workflow failure also adds a generic inline failure notice.
`implement` failure notices cover workflow stages without exposing raw logs.
Outside inline commands, existing response behavior is unchanged. These
reply-location rules do not change the modes' repository or publication side
effects.

Manual `/oc triage` applies one category label and one state label immediately,
replacing existing triage labels while preserving unrelated labels. It posts
an optional triage comment only when the agent returns one. The former
`/oc triage apply` confirmation step is no longer used.

Automatic triage runs in the separate `auto-triage.yml` workflow on newly opened
and reopened issues; `opencode.yml` handles only owner-issued commands. Issues
created by bot accounts are skipped, including issues created by Actions or an
agent using `GITHUB_TOKEN` (authored as `github-actions[bot]`). It applies one
category label and one state label, preserves unrelated labels, and posts
comments only when the triage outcome needs a note or an agent brief. Every
triage comment starts with the repository's AI-generated disclaimer. A
human-authored issue with a state label is left alone on `opened`; on
`reopened`, triage is re-evaluated and existing category/state labels are
replaced while unrelated labels are preserved.
The workflow never closes or assigns issues during triage.

For `implement-spec`, tickets are referenced with `Closes #...` in the PR body
and close when the PR is merged, following `git-workflow.md`.

## Issue implementation branches and pull requests

Issue-targeted `/oc implement` and `/oc implement-spec` run on the branch
`feat/issue-<N>`, where `<N>` is the issue number; no slug and no Actions run
id are added. A new pull request is titled after the source issue — its title
plus ` (#N)`, for example `Переименовать кнопку Администрирование (#25)` —
and references the issue in the body with `Closes #N`, so the issue closes
when the pull request is merged. For `implement-spec`, the agent's ticket
references are added the same way. The title of an already-open pull request
is never changed automatically, even when the issue is renamed later.

Before preparing the branch, the workflow searches this repository's pull
requests for ones referencing the issue through `Closes #N` in the body — or
the legacy `Refs #N` form that older pull requests still carry — and using an
allowed implementation branch: the current
`feat/issue-<N>` or the legacy `opencode/issue-<N>-<run_id>`, where the
suffix is the Actions run id or `local` from a manual run. Fork pull
requests and pull requests on other branch names are never matched. The
search lists up to 1000 pull requests and filters locally.

- Exactly one open match: its branch is checked out and its pull request is
  reused; work continues without creating a duplicate and the title stays as
  is.
- Several open matches: the run stops before the agent starts and posts the
  links to every match on the issue; nothing is picked automatically.
- Only closed or merged matches: the run stops with an explanation and the
  pull request links; no replacement branch or pull request is created.
- No matching pull request, but `feat/issue-<N>` already exists: the branch
  is reused and a pull request is created for it.
- No match and no branch: `feat/issue-<N>` is created from the default branch,
  then the pull request is opened.

The legacy pull request #26 for issue #25 (branch
`opencode/issue-25-50286859483`) is left without renaming; a repeated
issue-targeted run finds and reuses it by the legacy rule.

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
`issues: write`, `pull-requests: write`, and `actions: read`) and `GH_REPO`
pointing at the current repository, but never `OPENCODE_PUBLISH_TOKEN`.
`actions: read` is needed to recheck the PR budget immediately before a model
call, including on reruns. `gh` commands therefore target the current
repository by default and can read issues and pull requests beyond the current
thread. Read-only behaviour is enforced by the command allowlist, not by the
token's scope, so it is best-effort: the token itself could perform GitHub
writes if a command escaped the pattern rules.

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

The `implement` agent can run the documented read-only `gh` queries for
issue/spec and PR research in both issue and PR mode. Its job token also has
`actions: read` for the trusted budget recheck; because that same read-scoped
token is passed through `GH_TOKEN`, the agent process can technically access
Actions history too. Its instructions limit GitHub research to issues/specs and
PRs; this is not a token-level restriction. The publication token is used by
trusted workflow steps for the PR-branch write preflight and later publication;
it is never passed to the agent. For PR implementation, the workflow snapshots
its controller and OpenCode config from the trusted default branch before
checking out the PR source branch, then uses those snapshots for context,
agent execution, and publication.

## Authorization and publication

`GITHUB_TOKEN` is the repository-scoped token provided by GitHub Actions.
`GH_TOKEN` is an environment variable that the `gh` CLI reads for
authentication; when both are set, `gh` uses `GH_TOKEN` first, and when only
`GITHUB_TOKEN` is set, `gh` uses that token instead. The ask agent relies on
the second form. Workflow
adapters use `GITHUB_TOKEN` for limited comments and label changes.
`OPENCODE_PUBLISH_TOKEN` is used for branch pushes, PR creation, and
implementation completion comments so those events can start other workflows
automatically. Inline execution-failure notices use a separate job with
`GITHUB_TOKEN`, keeping write permissions out of the implementation agent job.

The agents have different authority:

- `triage` and `review` agents do not receive GitHub credentials. A trusted
  budget-check step in their jobs uses the read-only `actions` permission;
  workflow steps perform their limited comments and label operations.
- `ask` receives `GITHUB_TOKEN` and `GH_REPO` so its allowlisted read-only
  `git`/`gh` commands can work; the token includes `actions: read` for the
  trusted budget step, while its command allowlist does not expose Actions
  history queries. It never receives `OPENCODE_PUBLISH_TOKEN`.
  Workflow steps still post its comment. Its read-only behaviour is a
  best-effort command allowlist, not a token restriction; see
  "Read-only shell access for `ask`".
- `implement` receives a read-scoped `GITHUB_TOKEN` through `GH_TOKEN` for
  read-only `gh` queries, including `actions: read` for budget enforcement.
  The workflow adapter uses `OPENCODE_PUBLISH_TOKEN`
  for branch preflight, publication, and completion comments. Issue mode
  publishes the prepared branch and opens or reuses the matching issue PR; PR
  mode pushes commits to the original PR branch after checks pass.
  `implement-spec` receives no GitHub credential and
  remains issue-only.
- `full` works independently. It receives both `GITHUB_TOKEN` for its
  owner-authorized GitHub operations and `actions: read` budget checks, and
  `OPENCODE_PUBLISH_TOKEN` for publishing.
  It commits, pushes, creates the PR, and posts its success comment itself; no
  post-run success publication adapter runs for this mode. For push and PR
  creation, its instructions require a command-scoped `GH_TOKEN` set to
  `OPENCODE_PUBLISH_TOKEN`. For other GitHub operations it uses `GITHUB_TOKEN`.
  For an inline request, its task context supplies the review-thread root ID and
  directs it to reply there, falling back to a PR conversation comment if that
  fails. The workflow still runs `make check` after the agent when it detects
  changes; a failure gets a generic workflow-authored notice.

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

The workflow cannot push changes to a PR branch unless the publication token
can write to its source repository. PR implementation checks write access before
starting the agent and posts an explanation when it cannot prepare the branch.

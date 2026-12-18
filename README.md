# vaast-action

Run a [VAAST](https://xtrinel.com) security scan of your LLM endpoints in GitHub Actions. The action downloads the `vaast` CLI, verifies it, and runs `vaast scan` against the targets in your `vaast.yml`. The job fails when the scan finds something at or above your `fail-on` severity.

## Usage

```yaml
name: vaast
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read
  pull-requests: write # for the pull request comment

jobs:
  scan:
    runs-on: ubuntu-24.04
    services:
      app:
        image: ghcr.io/your-org/your-app:latest
        ports: ["8080:8080"]
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          persist-credentials: false
      - uses: Xtrinel-Group/vaast-action@<commit-sha> # v1
        env:
          PREVIEW_URL: http://localhost:8080
          APP_API_KEY: ${{ secrets.APP_API_KEY }}
        with:
          ci-token: ${{ secrets.VAAST_CI_TOKEN }}
```

With a `vaast.yml` like:

```yaml
version: 1
targets:
  - name: chat
    url: ${PREVIEW_URL}/api/chat
    auth:
      header: Authorization
      value: Bearer ${APP_API_KEY}
```

Pass target secrets through `env:` on the action step, as above. The action runs the CLI directly on the runner, so `localhost` reaches your `services:` ports.

I'd pin the action to a full commit SHA rather than `@v1`, and let Dependabot keep it current.

## Inputs

| Input | Default | What it does |
|---|---|---|
| `ci-token` | | Your VAAST CI token. Always pass it from a secret. |
| `config` | `vaast.yml` | Path to your config. |
| `profile` | `pr` | `pr`, `nightly` or `full`. |
| `fail-on` | from `vaast.yml` | Lowest severity that fails the job. |
| `version` | the version this release pins | The `vaast` CLI version. Only versions with a hash pinned in this repo's `versions/` can be used. |
| `fork-behavior` | `skip` | No token on a fork or Dependabot pull request: `skip` (pass with a notice) or `fail`. |
| `comment` | `true` | Post the scan summary on the pull request and keep that one comment up to date: `true` or `false`. |
| `api-base` | `https://api.xtrinel.com` | Only `https://api.xtrinel.com` is accepted, so your token can't be sent anywhere else. |
| `cosign-mirror` | `false` | `true` lets the action fetch cosign from `r2.xtrinel.com` when it can't download it from `github.com`. Either copy has to match the same pinned hash. |

## Outputs

| Output | |
|---|---|
| `skipped` | `true` when the scan was skipped (fork or Dependabot pull request without a token). |
| `exit-code` | `vaast`'s exit code: 0 clean, 1 findings, 2 config error, 3 permanent error (missing or rejected token, no entitlement, a request the API refuses), 4 retryable error (network, DNS, TLS or proxy failure, API rate limit or server error) or a target that couldn't be evaluated. Before CLI 0.1.0-rc.4, an unreachable API was 3. |
| `report-dir` | Directory with `junit.xml`, `vaast.json` and `pr-comment.md`. It's under `$RUNNER_TEMP`, not in your workspace. Use it to upload the reports as an artifact. |

## Pull request comment

On `pull_request` runs the action posts the scan summary as a comment, and on later runs it edits that same comment instead of adding a new one. The summary also goes to the job summary on every run.

- It needs `pull-requests: write`. Without it, or on fork pull requests (GitHub gives them a read-only token), the action prints a warning and leaves the job result alone. The comment never decides whether the job passes; the scan does.
- It only ever edits a comment that `github-actions[bot]` wrote and that starts with `<!-- vaast-pipelines -->`. Anyone else's comment is left alone, even with that marker in it.
- If a later run produces no report (a config or auth error, say), the comment is changed to say there are no results for that commit, so an old pass isn't left showing.
- The comment has findings metadata only (target name, probe, category, severity), the same as `vaast` sends to VAAST. No prompts or responses. On a public repository, anyone can read it.
- If two jobs in one workflow run this action on the same pull request, they share the comment. Set `comment: false` on all but one.

To keep the reports:

```yaml
      - uses: Xtrinel-Group/vaast-action@<commit-sha> # v1
        id: vaast
        with:
          ci-token: ${{ secrets.VAAST_CI_TOKEN }}
      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2
        if: always()
        with:
          name: vaast-reports
          path: ${{ steps.vaast.outputs.report-dir }}
```

`vaast.json` can hold response text if you turned evidence on. Artifacts are visible to anyone with read access to the repository.

## Forks and Dependabot

GitHub doesn't give repository secrets to pull requests from forks or to Dependabot, so those runs have no token. By default the action skips them and says so in the job summary. A skipped scan isn't a pass. Set `fork-behavior: fail` if you'd rather those runs fail.

A missing token anywhere else (your own branches, pushes, schedules) fails with exit code 3.

**Don't use `pull_request_target` to get secrets into fork pull requests.** If the pull request's code is checked out under `pull_request_target`, its `vaast.yml` decides where requests and your target secrets go. The action checks which commit is actually checked out and refuses to run in that case.

## How the CLI is verified

Before anything is unpacked, the action checks that:

1. the downloaded tarball's sha256 equals the hash pinned in this repository for that version and runner architecture, and
2. `SHA256SUMS` carries a valid cosign signature from the VAAST release key in `keys/`, and lists the same hash.

Both checks always run. If either fails, the job fails and nothing runs. Details are in [SECURITY.md](SECURITY.md).

The signature check uses a cosign binary the action downloads from GitHub's sigstore/cosign release and runs only if its sha256 matches `versions/cosign.json`. If your runners can't reach `github.com`, set `cosign-mirror: true` to fall back to a copy on `r2.xtrinel.com` (the same host the CLI comes from); it's checked against the same pin. Every download is retried up to four times; a hash or signature mismatch is never retried.

## Requirements

- Linux runners (x64 or arm64). On macOS or Windows runners the action fails with a clear message. For other CI systems (GitLab, Azure DevOps, Jenkins), see the CI platforms section of the [VAAST docs](https://docs.xtrinel.com).
- `bash`, `curl`, `tar`, `git` and `python3`, all on GitHub's hosted Ubuntu runners.

## What this repository contains

Only the wrapper: `action.yml`, the scripts it runs, the release key and the version pins. The probes and detection logic live in the `vaast` CLI and the VAAST service, not here.

## Versions

Releases are tagged `vX.Y.Z`, and `v1` moves to the latest `v1.x.y` release. It only ever moves forward. Pre-releases (`v1.3.0-rc.1`) never move `v1`. Each release pins one `vaast` CLI version as its default, with that version's hash in `versions/`.

`@v1` is convenient, but whoever can move that tag decides what runs in your pipeline. Pinning a full commit SHA (with the version in a comment, as in the examples above) means a change only reaches you through a Dependabot pull request you review.

## License

Apache-2.0. See [LICENSE](LICENSE).

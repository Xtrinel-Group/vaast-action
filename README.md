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
| `api-base` | `https://api.xtrinel.com` | Only `https://api.xtrinel.com` is accepted, so your token can't be sent anywhere else. |

## Outputs

| Output | |
|---|---|
| `skipped` | `true` when the scan was skipped (fork or Dependabot pull request without a token). |
| `exit-code` | `vaast`'s exit code: 0 clean, 1 findings, 2 config error, 3 auth, 4 target unreachable. |

## Forks and Dependabot

GitHub doesn't give repository secrets to pull requests from forks or to Dependabot, so those runs have no token. By default the action skips them and says so in the job summary. A skipped scan isn't a pass. Set `fork-behavior: fail` if you'd rather those runs fail.

A missing token anywhere else (your own branches, pushes, schedules) fails with exit code 3.

**Don't use `pull_request_target` to get secrets into fork pull requests.** If the pull request's code is checked out under `pull_request_target`, its `vaast.yml` decides where requests and your target secrets go. The action checks which commit is actually checked out and refuses to run in that case.

## How the CLI is verified

Before anything is unpacked, the action checks that:

1. the downloaded tarball's sha256 equals the hash pinned in this repository for that version and runner architecture, and
2. `SHA256SUMS` carries a valid cosign signature from the VAAST release key in `keys/`, and lists the same hash.

Both checks always run. If either fails, the job fails and nothing runs. Details are in [SECURITY.md](SECURITY.md).

## Requirements

- Linux runners (x64 or arm64). On macOS or Windows runners the action fails with a clear message. For other CI systems, use the `vaast` container image.
- `bash`, `curl`, `tar`, `git` and `python3`, all on GitHub's hosted Ubuntu runners.

## What this repository contains

Only the wrapper: `action.yml`, the scripts it runs, the release key and the version pins. The probes and detection logic live in the `vaast` CLI and the VAAST service, not here.

## License

Apache-2.0. See [LICENSE](LICENSE).

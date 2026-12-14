# Security Policy

## What this action does with your secrets

- **CI token.** It's read from the `ci-token` input and handed to `vaast` through its environment (`VAAST_CI_TOKEN`). It's never put on a command line, written to a file, `$GITHUB_ENV`, `$GITHUB_OUTPUT` or the job summary. It's masked with `::add-mask::` before any other step runs. The token is only ever sent to `https://api.xtrinel.com`; the `api-base` input accepts nothing else.
- **Target secrets.** Every `${VAR}` your `vaast.yml` references is masked in the job log too (values of 4 characters or more). `vaast` itself also keeps them out of its reports.
- **Target output.** `vaast` runs with workflow command processing stopped, so text a target sends back can't set masks, annotations or anything else on the runner.

## How the CLI is verified

The action downloads the `vaast` CLI from `https://r2.xtrinel.com/vaast-cli/<version>/` and checks it before it's unpacked:

1. The tarball's sha256 must equal the hash pinned in this repository (`versions/<version>.json`). The pin is part of the action ref you use, so nothing on the download server can change what runs.
2. `SHA256SUMS` must have a valid cosign signature (with a transparency log entry) from the VAAST release key in `keys/vaast-cli-release.pub`, which also lives in this repository and is never downloaded. Its line for the tarball must match the pinned hash.

Neither check can be turned off. If either fails, nothing is unpacked or run. cosign itself is installed with `sigstore/cosign-installer` pinned to a commit, at a fixed cosign version.

## Runs this action refuses

- `pull_request_target` with the pull request's code checked out (its head commit, or a merge commit that has it as a parent). That combination would run the pull request's `vaast.yml` with your secrets. Use `on: pull_request`.
- A missing token on your own branches (exit 3). Fork and Dependabot pull requests, which don't get secrets, are skipped with a notice, or fail if you set `fork-behavior: fail`.

## Reporting a Vulnerability

If you find a security issue in this action, please report it to:

**security@xtrinel.com**

Or use GitHub's private vulnerability reporting on this repository. Include a description, steps to reproduce and the impact you see. We'll respond within 72 hours and coordinate disclosure with you.

## Supported Versions

Security fixes go into the latest `v1` release. Pin the action to a full commit SHA and let Dependabot move it forward.

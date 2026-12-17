# versions

One file per vaast CLI version the action can install, named `<version>.json`:

```json
{
  "version": "0.1.0",
  "targets": {
    "x86_64-unknown-linux-musl": "<sha256 of vaast-0.1.0-x86_64-unknown-linux-musl.tar.gz>",
    "aarch64-unknown-linux-musl": "<sha256 of vaast-0.1.0-aarch64-unknown-linux-musl.tar.gz>"
  }
}
```

A new CLI version gets a new file here and a new action release. The hashes come from the release's verified `SHA256SUMS`. A version without a file here can't be installed.

`cosign.json` pins the cosign binary the action downloads to check those signatures:

```json
{
  "version": "v2.6.6",
  "assets": {
    "cosign-linux-amd64": "<sha256 of cosign-linux-amd64>",
    "cosign-linux-arm64": "<sha256 of cosign-linux-arm64>"
  }
}
```

The hashes come from that cosign release's `cosign_checksums.txt`, after checking its signature. The action fetches the binary from GitHub (or, with `cosign-mirror: true`, from `https://r2.xtrinel.com/cosign/<version>/` after GitHub has failed) and runs it only if it matches this pin.

Dependabot can't see this pin, so `.github/workflows/cosign-pin-watch.yml` checks cosign's latest release every week and opens an issue once a newer one has been out for 7 days. It never edits the pin; the issue lists the steps.

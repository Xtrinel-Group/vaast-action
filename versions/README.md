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

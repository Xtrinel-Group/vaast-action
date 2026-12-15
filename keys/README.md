# keys

`vaast-cli-release.pub` is the public half of the key that signs every vaast CLI release's `SHA256SUMS`. The action checks releases against this file and never downloads a key.

The action still installs only versions with a hash pinned in `versions/`. Until the first CLI release is pinned there, it refuses to install anything.

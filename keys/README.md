# keys

`vaast-cli-release.pub` is the public half of the key that signs every vaast CLI release's `SHA256SUMS`. The action checks releases against this file and never downloads a key.

It's added together with the first CLI release. Until then the action refuses to install anything.

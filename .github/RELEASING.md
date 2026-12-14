# Releasing

1. Merge everything for the release into `main` and wait for the self-test (`lint`, `unit`, `action`) to pass on the merge commit.
2. Make sure `action.yml`'s default `version` has a pin in `versions/<version>.json`. The release workflow refuses to release without one.
3. Create a GitHub Release with a new tag `vX.Y.Z` on that commit of `main`. Tick "Set as a pre-release" for `vX.Y.Z-rc.N` tags, and only for those.
4. Publishing the release starts `.github/workflows/release.yml`. It waits for approval on the `release` environment, checks the tag, that the commit is on `main`, the self-test results and the version pin, then moves `vX` to the release. It never moves `vX` backwards.

The workflow doesn't create tags or releases, and doesn't publish to the Marketplace. Listing a release on the Marketplace is the checkbox on the release form.

If something's wrong with a release, publish a fixed `vX.Y.Z+1`. Don't move or delete tags by hand: people pin them.

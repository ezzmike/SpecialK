# Release checklist

1. Update CHANGELOG.md and the pinned README example. Use a stable semantic version.
2. Run `uv version 0.1.1` with the new version, refresh `uv lock`, test, and commit pyproject.toml, uv.lock and documentation.
3. Merge to main and check CI. From the clean, updated main branch, tag the matching commit.

```sh
git tag -a v0.1.1 -m "SpecialK v0.1.1"
git push origin v0.1.1
```

The release workflow repeats the Linux and Windows checks, verifies the tag against project metadata, builds a wheel and source archive, smoke-tests the wheel, and publishes both with SHA256SUMS to GitHub Releases. No PyPI credentials are required. Verify the assets from a clean environment. If a released build needs a fix, issue a new patch version instead of changing a tag.

The source archive includes the operator and development guides and the project lockfile. To check a downloaded source release, unpack the archive, change into its top-level directory and run `uv sync --locked` followed by `uv run --frozen specialk preview --example`.

# Flag a release for updates

In GitHub Actions, run **Flag release** with the same version and target.
The workflow uses the already-published installer.

- It reads the baked channel from the version's `release.json`.
- It verifies the installer against its checksum and manifest.
- Stable updates `appcast.xml`. Beta updates `appcast-beta.xml`.
- Stable also advances the beta feed if the stable version is newer.
- For a stable production release it updates the latest installer link.
- A missing manifest or an invalid artifact prevents promotion.
- The workflows share a concurrency group for each target.
- Feed updates prevent downgrades.

To publish and flag in one run, set `publish=true` and `flag_update=true`.
See [Prepare and publish releases](releases.md) for quiet releases.

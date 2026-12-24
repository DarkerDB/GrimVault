# Prepare and publish releases

The Release workflow builds, tests, packages and signs GrimVault.
Maintainers publish and enable updates through separate workflow inputs.

## Prepare on Windows

`tools/release/prepare-windows.ps1` prepares signed artifacts locally.
Install NSIS (`makensis`) and `signtool`.
Supply signing credentials through the environment.
It takes `-Version`, `-Stage`, `-Channel` and the full `-SourceRevision`.
It validates the staged payload. Run the installer on a clean test machine.
The script leaves publication to the release workflow.

## Publish a quiet release

1. In GitHub Actions, run **Release** with the desired version and target.
2. Set `channel=stable`, `publish=true` and `flag_update=false`.
3. Share the versioned installer URL from the job's output.

The job writes the signed installer, its checksum and `release.json` once.
A quiet release leaves the update feeds and latest download unchanged.
If a partial upload reserves the version before its manifest, use a new one.
Open [Update feeds](update-feeds.md) when that exact installer is ready.

Published GitHub prereleases trigger signed build and artifact publication.
Stable GitHub release events build artifacts. Use a manual run to publish.

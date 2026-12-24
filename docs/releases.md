# Prepare and publish releases

The **Release** workflow builds, tests, packages and signs GrimVault.
Publication requires approval.

## Prepare on Windows

`tools/release/prepare-windows.ps1` prepares signed artifacts locally.
Install NSIS (`makensis`) and `signtool`.
Supply signing credentials through the environment.
It takes `-Version`, `-Stage`, `-Channel` and the full `-SourceRevision`.
It validates the staged payload. Run the installer on a clean test machine.
The script leaves publication to the release workflow.

## Share a link

1. In GitHub Actions, run **Release** with `version` and `target_env`.
2. Set `channel=stable`, `publish=true` and `rollout=link-only` (the default).
3. Share the versioned installer URL from the job's output.

The production path for version `2.1.3` looks like this.

```text
grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe
```

The job writes the installer, its checksum and `release.json` once.
The website download and both update feeds stay unchanged.
If the upload stops before the manifest is written, use a new version.

You can [promote the same installer](update-feeds.md) later.
To promote it in this run, choose `rollout=website` or `rollout=everyone`.

GitHub prerelease events publish a versioned beta installer.
Stable GitHub release events build artifacts. Use a manual run to publish.

# Promote a release

Run **Flag release** with the [published](releases.md) version and target.
It reads the channel from `release.json` and reuses the signed installer.
It checks the installer against its checksum and manifest.

## Website only

Choose `target_env=prod` and `rollout=website` (the default rollout).
This requires a stable release.

- New downloads get `grimvault/latest/GrimVault-Setup.exe` and its checksum.
- Both update feeds stay unchanged.
- The job reserves the version in `latest/release.json` before uploading.
- If that upload stops, retry the same version to finish it.

## Update installed clients

Choose `rollout=everyone` with or without the website step first.

- Stable updates `appcast.xml`. Beta updates `appcast-beta.xml`.
- Stable also advances the beta feed unless it already has a newer version.
- Production stable releases also update the website download.

Both workflows share a concurrency group per target.
The website and feeds refuse downgrades.

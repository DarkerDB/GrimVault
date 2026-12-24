# GrimVault

GrimVault is a Windows desktop app that reads Dark and Darker tooltips.
It shows DarkerDB prices beside them.

## Run and test

Run these from PowerShell after [setting up the build](docs/build.md).

```powershell
pwsh -File tools/dev-run.ps1
pwsh -File tools/check-build.ps1
```

## Offline example

Check how the updater orders a final version and its release candidate.

```bash
python3 -B -c 'from tools.release.winsparkle_version import compare_versions; print(compare_versions("2.1.3", "2.1.3-rc.1"))'
```

```text
1
```

A result of `1` means the first version is newer.

## Guides

- [Install and use GrimVault](docs/usage.md)
- [Build on Windows](docs/build.md)
- [Build from a WSL checkout](docs/wsl.md)
- [Run tests](docs/testing.md)
- [OCR models](docs/models.md)
- [Prepare and publish releases](docs/releases.md)
- [Promote a release](docs/update-feeds.md)

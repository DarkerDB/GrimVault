# GrimVault

A Windows desktop app that reads Dark and Darker tooltips and shows DarkerDB
prices beside them.

The source lives in WSL at `~/.katforge/realms/grimvault`. Windows builds it.

## First-time setup

Map WSL to a drive letter, since Qt's tools need one:

```
net use W: \\wsl.localhost\Ubuntu /persistent:yes
```

Install, then restart the shell:

1. Visual Studio Build Tools 2022, with Desktop development with C++.
2. CMake 3.28 or newer: `winget install Kitware.CMake`.
3. Ninja: `winget install Ninja-build.Ninja`.
4. vcpkg, cloned to `%USERPROFILE%\vcpkg`, bootstrapped, with `VCPKG_ROOT` set.

The first configure builds Qt6, OpenCV, ONNX Runtime and WinSparkle from
source: about an hour and 12 GB.

## Run

Start the KATforge dev runtime, then build and run from Windows PowerShell:

```bash
hearth setup --start
```

```powershell
wsl.exe bash -lc 'cd ~/.katforge/realms/grimvault && pwsh.exe -File "$(wslpath -w tools/run-dev.ps1)"'
```

Or build and test from WSL:

```bash
cmd.exe /c "$(wslpath -w tools/build/wsl-build.bat)"
cmd.exe /c "$(wslpath -w tools/build/wsl-test.bat)"
```

- The build tree stays on Windows, in `%LOCALAPPDATA%\GrimVault\build\<preset>`.
- `run-dev.ps1` builds RelWithDebInfo and runs with `--debug`.
- It sets `GRIMVAULT_DEV_RESOURCES` to the repo and `GRIMVAULT_DISABLE_UPDATES=1`.
- It installs a `grimvault` command on your PATH; `grimvault --help` lists it.
- `grimvault --env qa status` points a dev or QA build at another stage.

| Stage | API                    | Sign-in                 |
| ----- | ---------------------- | ----------------------- |
| dev   | `api.dev.darkerdb.com` | `auth.dev.darkerdb.com` |
| qa    | `api.qa.darkerdb.com`  | `auth.qa.darkerdb.com`  |
| prod  | `api.darkerdb.com`     | `auth.darkerdb.com`     |

## Where things live

- Data, logs and settings: `%LOCALAPPDATA%\GrimVault\<env>\`.
- Production leaves out the `<env>` folder.
- `tools/anchor-log-summary.sh` summarizes the newest session's tracking log.
- A failed build prints its first error and tails `configure.log` or `build.log`.

## Release

`tools/release/prepare-windows.ps1` builds, tests and signs an installer
locally, without publishing it.

- Signing credentials come from the `releases` vault, through the environment.
- `.github/workflows/release.yml` builds and publishes; `publish=true` needs
  approval, and releases default to **link-only** (`rollout: link-only`).

Releases move through up to three stages using the exact same signed installer:

### 1. Link only (default)

Uploads the signed `stable` installer, `.sha256`, and `release.json` manifest
write-once to its own versioned URL without changing the website `latest`
download or either auto-update feed. Use this to test a build before players
get it. Re-publishing an already-used version fails; if an upload is
interrupted before `release.json` is written, publish a new version instead.

1. Run **Actions -> Release** (`workflow_dispatch`) with:
   - `version`: e.g. `2.1.3`
   - `target_env`: `prod` (or `qa`)
   - `channel`: `stable`
   - `publish`: `true`
   - `rollout`: `link-only` (default)
2. Share the direct download URL printed by the job:
   `https://releases.darkerdb.com/grimvault/<version>/GrimVault-Setup-prod-<version>.exe`

### 2. Website only (new downloads, no auto-update prompt)

Updates `grimvault/latest/GrimVault-Setup.exe` (with `.sha256` and
`latest/release.json`) from the already-signed `prod` `stable` installer so
new downloads receive it, while leaving both `appcast.xml` and
`appcast-beta.xml` untouched. Existing installations are not prompted, and
clients installed from the website will never be downgraded and will pick up
the next flagged version normally. Moving the website to an older version than
it already serves is refused; `latest/release.json` is written first to reserve
the version, so if an upload is interrupted, re-run the same version to finish.

1. Run **Actions -> Flag release** (`.github/workflows/flag-release.yml`) with:
   - `version`: e.g. `2.1.3`
   - `target_env`: `prod`
   - `rollout`: `website` (default)

### 3. Everyone (website + auto-update feeds)

Promotes the exact already-signed installer to the website and auto-update
feeds (works whether or not step 2 ran first):

1. Run **Actions -> Flag release** (`.github/workflows/flag-release.yml`) with:
   - `version`: e.g. `2.1.3`
   - `target_env`: `prod` (or `qa`)
   - `rollout`: `everyone`
2. The workflow reads the baked channel from `<version>/release.json`, verifies
   the published `.exe` against both `.sha256` and `release.json`, updates the
   matching channel feed (`appcast.xml` for `stable`, advancing
   `appcast-beta.xml` if the beta feed is older so beta users move onto the new
   stable release), and updates `grimvault/latest/GrimVault-Setup.exe` for
   `prod` + `stable`.

To build, publish, and promote in one run, set `publish=true` and
`rollout=website` or `rollout=everyone` in **Release**. Release and Flag
release share a per-target concurrency group so promotions cannot race, and
both website and feed updates fail closed rather than offering an older version.

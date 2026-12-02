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
- `.github/workflows/release.yml` publishes; `publish=true` needs approval.

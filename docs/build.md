# Build on Windows

With Git installed, clone the repository to a Windows drive from PowerShell.

```powershell
git clone https://github.com/DarkerDB/GrimVault.git
Set-Location GrimVault
```

## Setup

Use WinGet from Windows PowerShell.

```powershell
powershell.exe -File tools/dev-setup.ps1
```

For manual setup, install these instead.

- Visual Studio Build Tools 2022 with Desktop development with C++
- PowerShell 7, CMake 3.28 or newer and Ninja
- vcpkg, bootstrapped with `VCPKG_ROOT` set to its directory

## Build and test

Open a fresh PowerShell session.
The runner defaults to the development service.
For public sign-in, use `pwsh -File tools/dev-run.ps1 -Env prod`.
The first build compiles vcpkg dependencies, including Qt and OpenCV.
CMake fetches the pinned ONNX Runtime and DirectML packages.

```powershell
pwsh -File tools/dev-run.ps1
pwsh -File tools/check-build.ps1
```

- The runner defaults to the RelWithDebInfo `windows-msvc-test` preset.
- It launches with debug logging, local resources and automatic updates off.
- Use `-NoDebug` for a normal launch or `-NoRun` to build without opening it.
- It writes [a wrapper](usage.md#from-powershell) in `%USERPROFILE%\.bin`.
- A Windows checkout builds under `build/windows-msvc-test/`.
- A mapped network checkout builds under `%LOCALAPPDATA%\GrimVault\build`.

[Test suites and build logs](testing.md) covers the checks.
[WSL checkouts](wsl.md) covers the drive mapping for Windows build tools.

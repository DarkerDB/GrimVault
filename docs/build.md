# Build on Windows

With Git installed, clone the repository to a Windows drive from PowerShell.

```powershell
git clone https://github.com/DarkerDB/GrimVault.git
Set-Location GrimVault
```

- Install Visual Studio Build Tools 2022 with Desktop development with C++.
- Install Git, PowerShell 7, CMake 3.28 or newer, and Ninja.
- Clone and bootstrap vcpkg and set `VCPKG_ROOT` to its directory.
- `tools/dev-setup.ps1` installs the prerequisites using WinGet.

```powershell
pwsh -File tools/dev-setup.ps1
```

Open a fresh PowerShell session after setup.
The first build compiles vcpkg dependencies, including Qt and OpenCV.
CMake fetches the pinned ONNX Runtime and DirectML packages.

```powershell
pwsh -File tools/dev-run.ps1
pwsh -File tools/check-build.ps1
```

- The runner defaults to the RelWithDebInfo `windows-msvc-test` preset.
- It launches with debug logging, local resources and automatic updates off.
- Use `-NoDebug` for a normal launch or `-NoRun` to build without opening it.
- The runner installs the `grimvault` command for your Windows user.
- A Windows checkout builds under `build/windows-msvc-test/`.
- A mapped network checkout builds under `%LOCALAPPDATA%\GrimVault\build`.

[Test suites and build logs](testing.md) covers the checks.
[WSL checkouts](wsl.md) covers the drive mapping for Windows build tools.

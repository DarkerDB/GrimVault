# Build from a WSL checkout

A Windows-native clone is the simplest [build setup](build.md).
For sources stored in WSL, map the distribution root to `W:` from Windows.
The PowerShell wrappers expect that drive when launched from WSL.
Replace `DISTRO` with your WSL distribution name.

```powershell
net use W: "\\wsl.localhost\DISTRO" /persistent:yes
```

In Windows PowerShell, open the checkout through its `W:` path.

```powershell
pwsh -File tools/dev-run.ps1
pwsh -File tools/check-build.ps1
```

Or use the batch wrappers in a WSL shell from the checkout:

```bash
cmd.exe /c "$(wslpath -w tools/build/wsl-build.bat)"
cmd.exe /c "$(wslpath -w tools/build/wsl-test.bat)"
```

The wrappers expect Visual Studio Build Tools 2022 in its default location.
Build outputs use the Windows user's local GrimVault build directory.

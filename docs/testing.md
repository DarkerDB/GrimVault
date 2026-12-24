# Test the build

From the repository root in PowerShell, use the Windows test preset.

```powershell
pwsh -File tools/check-build.ps1
pwsh -File tools/check-build.ps1 -Tests -Label integration
pwsh -File tools/check-build.ps1 -Tests -Label e2e
```

- The first command configures, builds and runs the unit tests.
- `-Tests` uses the configured build. `-Label` selects a CTest suite.
- Integration tests exercise the renderer. The E2E suite uses saved captures.
- The script points to `configure.log` and `build.log` when a build fails.

The same suites have CTest presets for a standard Windows build tree.

```powershell
ctest --preset unit
ctest --preset integration
ctest --preset e2e
```

The release tests use temporary files and require Python and Bash on `PATH`.

```bash
python -m pip install pynacl==1.5.0 pyyaml==6.0.2
python -m unittest tools/release/test_appcast.py
```

Pull request CI builds and tests an unsigned installer on a hosted runner.
Its upgrade fixture uses a prior published installer.

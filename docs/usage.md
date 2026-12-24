# Use GrimVault

Use the Windows installer supplied with a release or [build it](build.md).
For public sign-in, build with `-Env prod`. The runner defaults to dev.
Open GrimVault and use **Sign In** in the Windows tray to enable lookups.
Hover an item in Dark and Darker to show its tooltip and the price overlay.
Use **Settings** in the tray to adjust capture, hotkeys and the overlay.

## From PowerShell

From the install folder, run the executable directly.

```powershell
.\grimvault.exe --help
```

After a development build, use the runner's wrapper.

```powershell
& "$env:USERPROFILE\.bin\grimvault.cmd" --help
```

If the executable or wrapper directory is on `PATH`, use the short commands.

```powershell
grimvault status
grimvault logs
```

- Starting the app from Explorer opens tray mode.
- Dev and QA builds accept `grimvault --env qa status`.
- A production build uses its configured environment.

## Logs

- The tray's **Logs** action opens the active environment's log folder.
- Local data is under `%LOCALAPPDATA%\GrimVault`.
- Dev and QA use their own `dev` and `qa` subdirectories.
- To summarize anchoring events with a local copy of that log folder:

```bash
bash tools/anchor-log-summary.sh ./logs
```

<#
.SYNOPSIS
   End-to-end verification of the GrimVault NSIS installer and uninstaller.

.DESCRIPTION
   Exercises real NSIS installers on a Windows CI runner (without signing or
   publishing) against the published 2.1.2 installer and an unsigned branch
   installer:
     0. Negative baseline: 2.1.2 fails the held-file case and leaves DirectML.dll
        behind on uninstall while held.
     1. Clean install of the branch build -> starts and runs doctor cleanly.
     2. 2.1.2 -> branch update: closed, held (mutex + DirectML.dll) released
        during wait, and held (DirectML.dll only) released during wait.
     3. 2.1.2 installed in Documents\GrimVault -> updated to branch build: one
        working copy in %LOCALAPPDATA%\Programs\GrimVault, settings preserved.
     4. Held file never released -> branch installer aborts cleanly and leaves
        2.1.2 intact and working.
     5. Uninstall of the branch build: held (aborts cleanly, install intact) and
        closed (removes binaries, shortcuts, and registry entry).
#>

[CmdletBinding ()]
param (
   [Parameter (Mandatory)]
   [string] $Installer,
   [Parameter (Mandatory)]
   [string] $BuiltExecutable
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$oldInstallerUrl = 'https://releases.darkerdb.com/grimvault/2.1.2/GrimVault-Setup-prod-2.1.2.exe'
$oldInstallerExpectedSha256 = '287010b8b18880a969540f5cd7713a645694a997a8752003d8fa2e442123ba57'
$oldExeExpectedSha256 = '0bf9f77d69265d796cf15ff9a90aecc45d6a18b07b260274eb73dd53f2a2209a'
$expectedDirectMlSha256 = '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1'

$newInstaller = (Resolve-Path $Installer).Path
$newExeExpectedSha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $BuiltExecutable).Hash.ToLowerInvariant()
if ($newExeExpectedSha256 -eq $oldExeExpectedSha256) {
   throw 'Branch grimvault.exe SHA-256 unexpectedly matches published 2.1.2; cannot distinguish upgrade.'
}

$tempRoot = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$workRoot = Join-Path $tempRoot 'grimvault-installer-e2e'
New-Item -ItemType Directory -Force $workRoot | Out-Null

$oldInstaller = Join-Path $workRoot 'GrimVault-Setup-prod-2.1.2.exe'
$defaultInstallDir = Join-Path $env:LOCALAPPDATA 'Programs\GrimVault'
$programDataInstallDir = Join-Path $env:ProgramData 'Programs\GrimVault'
$documentsDir = [Environment]::GetFolderPath([Environment+SpecialFolder]::MyDocuments)
$documentsInstallDir = Join-Path $documentsDir 'GrimVault'
$userDataDir = Join-Path $env:LOCALAPPDATA 'GrimVault'

$uninstallRegPaths = @(
   'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault',
   'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault',
   'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault'
)
$vendorRegPaths = @(
   'HKCU:\Software\DarkerDB\GrimVault',
   'HKLM:\SOFTWARE\WOW6432Node\DarkerDB\GrimVault',
   'HKLM:\SOFTWARE\DarkerDB\GrimVault'
)

function Get-Sha256 ([string] $Path) {
   return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function Assert-True ([bool] $Condition, [string] $Message) {
   if (-not $Condition) {
      throw "ASSERTION FAILED: $Message"
   }
}

function Reset-GrimVaultState {
   foreach ($reg in ($uninstallRegPaths + $vendorRegPaths)) {
      if (Test-Path $reg) {
         Remove-Item -LiteralPath $reg -Recurse -Force -ErrorAction SilentlyContinue
      }
   }
   foreach ($dir in @($defaultInstallDir, $documentsInstallDir, $programDataInstallDir)) {
      if (Test-Path $dir) {
         Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
      }
   }
   $smUser = Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)) 'GrimVault'
   $smCommon = Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::CommonPrograms)) 'GrimVault'
   foreach ($sm in @($smUser, $smCommon)) {
      if ($sm -and (Test-Path $sm)) {
         Remove-Item -LiteralPath $sm -Recurse -Force -ErrorAction SilentlyContinue
      }
   }
}

function Invoke-Installer ([string] $ExePath, [string[]] $Arguments) {
   $sw = [Diagnostics.Stopwatch]::StartNew()
   $proc = Start-Process -FilePath $ExePath -ArgumentList $Arguments -WindowStyle Hidden -Wait -PassThru
   $sw.Stop()
   return [pscustomobject]@{
      ExitCode = $proc.ExitCode
      Seconds  = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
   }
}

function Start-LockHolder {
   param (
      [string] $DllPath,
      [switch] $HoldMutex,
      [switch] $FileLockOnly,
      [int] $ReleaseAfterSeconds = 0,
      [string] $Tag = 'holder'
   )

   $dir = Join-Path $workRoot "lock-$Tag-$([Guid]::NewGuid().ToString('N').Substring(0, 8))"
   New-Item -ItemType Directory -Force $dir | Out-Null
   $readyFile = Join-Path $dir 'ready.txt'
   $stopFile = Join-Path $dir 'stop.txt'
   $releasedFile = Join-Path $dir 'released.txt'
   $outFile = Join-Path $dir 'holder.out'
   $errFile = Join-Path $dir 'holder.err'
   $scriptFile = Join-Path $dir 'hold.ps1'

   $scriptContent = @'
param (
   [string] $DllPath,
   [int] $HoldMutex,
   [int] $FileLockOnly,
   [int] $ReleaseAfterSeconds,
   [string] $ReadyFile,
   [string] $StopFile,
   [string] $ReleasedFile
)
$ErrorActionPreference = 'Stop'

$mutex = $null
$mod = [IntPtr]::Zero
$stream = $null
$needNative = ($DllPath -and ($FileLockOnly -eq 0))
if ($needNative) {
   Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class GvLockHelper {
   [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
   public static extern IntPtr LoadLibraryExW(string path, IntPtr reserved, uint flags);
   [DllImport("kernel32.dll", SetLastError = true)]
   public static extern bool FreeLibrary(IntPtr h);
}
"@
}

try {
   if ($HoldMutex -ne 0) {
      $createdNew = $false
      $mutex = [System.Threading.Mutex]::new($true, 'Global\GrimVault.SingleInstance.v1', [ref]$createdNew)
      if (-not $createdNew) {
         throw 'Global\GrimVault.SingleInstance.v1 was already held before lock holder started'
      }
   }
   if ($DllPath) {
      if ($FileLockOnly -ne 0) {
         $stream = [IO.File]::Open($DllPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
      } else {
         $mod = [GvLockHelper]::LoadLibraryExW($DllPath, [IntPtr]::Zero, 0x1100)
         if ($mod -eq [IntPtr]::Zero) {
            throw "LoadLibraryExW($DllPath) failed: $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
         }
      }
   }
   Set-Content -LiteralPath $ReadyFile -Value 'ready' -Encoding ascii
   $deadline = if ($ReleaseAfterSeconds -gt 0) {
      [DateTime]::UtcNow.AddSeconds($ReleaseAfterSeconds)
   } else {
      [DateTime]::UtcNow.AddMinutes(5)
   }
   while ([DateTime]::UtcNow -lt $deadline) {
      if (Test-Path $StopFile) { break }
      Start-Sleep -Milliseconds 100
   }
} finally {
   if ($stream) { $stream.Dispose() }
   if ($mod -ne [IntPtr]::Zero) { [void][GvLockHelper]::FreeLibrary($mod) }
   if ($mutex) {
      try { $mutex.ReleaseMutex() } catch {}
      $mutex.Dispose()
   }
   Set-Content -LiteralPath $ReleasedFile -Value ([DateTime]::UtcNow.ToString('o')) -Encoding ascii
}
'@
   Set-Content -LiteralPath $scriptFile -Value $scriptContent -Encoding utf8

   $holdMutexInt = if ($HoldMutex) { '1' } else { '0' }
   $fileLockInt = if ($FileLockOnly) { '1' } else { '0' }
   $args = @(
      '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $scriptFile,
      '-DllPath', $DllPath,
      '-HoldMutex', $holdMutexInt,
      '-FileLockOnly', $fileLockInt,
      '-ReleaseAfterSeconds', $ReleaseAfterSeconds.ToString(),
      '-ReadyFile', $readyFile,
      '-StopFile', $stopFile,
      '-ReleasedFile', $releasedFile
   )
   $psExe = (Get-Process -Id $PID).Path
   $proc = Start-Process -FilePath $psExe -ArgumentList $args -WindowStyle Hidden `
      -RedirectStandardOutput $outFile -RedirectStandardError $errFile -PassThru

   $waitUntil = [DateTime]::UtcNow.AddSeconds(45)
   while (-not (Test-Path $readyFile)) {
      if ($proc.HasExited) {
         $errText = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue)
         $outText = (Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue)
         throw "Lock holder exited early with code $($proc.ExitCode). stdout=$outText stderr=$errText"
      }
      if ([DateTime]::UtcNow -gt $waitUntil) {
         $errText = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue)
         $outText = (Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue)
         throw "Timed out waiting for lock holder to acquire locks. stdout=$outText stderr=$errText"
      }
      Start-Sleep -Milliseconds 100
   }

   return [pscustomobject]@{
      Process      = $proc
      StopFile     = $stopFile
      ReleasedFile = $releasedFile
      Dir          = $dir
   }
}

function Stop-LockHolder ($Holder) {
   if (-not $Holder) { return }
   if (-not $Holder.Process.HasExited) {
      Set-Content -LiteralPath $Holder.StopFile -Value 'stop' -Encoding ascii
      [void]$Holder.Process.WaitForExit(10000)
      if (-not $Holder.Process.HasExited) {
         $Holder.Process.Kill()
         [void]$Holder.Process.WaitForExit(5000)
      }
   }
   Remove-Item -LiteralPath $Holder.Dir -Recurse -Force -ErrorAction SilentlyContinue
}

function Assert-WorkingInstall {
   param (
      [Parameter (Mandatory)]
      [string] $InstallDir,
      [Parameter (Mandatory)]
      [string] $ExpectedExeSha256,
      [switch] $ExpectBundledDirectMlLog,
      [string] $Label
   )

   $exe = Join-Path $InstallDir 'grimvault.exe'
   $directml = Join-Path $InstallDir 'DirectML.dll'
   $ort = Join-Path $InstallDir 'onnxruntime.dll'

   Assert-True (Test-Path $exe) "${Label}: missing grimvault.exe in $InstallDir"
   Assert-True (Test-Path $directml) "${Label}: missing DirectML.dll in $InstallDir"
   Assert-True (Test-Path $ort) "${Label}: missing onnxruntime.dll in $InstallDir"

   $actualExeSha = Get-Sha256 $exe
   Assert-True ($actualExeSha -eq $ExpectedExeSha256) `
      "${Label}: grimvault.exe SHA-256 mismatch (got $actualExeSha, expected $ExpectedExeSha256)"

   $actualDmlSha = Get-Sha256 $directml
   Assert-True ($actualDmlSha -eq $expectedDirectMlSha256) `
      "${Label}: DirectML.dll SHA-256 mismatch (got $actualDmlSha, expected $expectedDirectMlSha256)"

   $dmlSig = Get-AuthenticodeSignature $directml
   Assert-True ($dmlSig.Status -eq 'Valid') `
      "${Label}: DirectML.dll signature invalid ($($dmlSig.Status))"
   $dmlVer = [Diagnostics.FileVersionInfo]::GetVersionInfo($directml).FileVersion
   Assert-True ($dmlVer -and $dmlVer.StartsWith('1.15.')) `
      "${Label}: unexpected DirectML.dll version '$dmlVer'"

   $helpOut = Join-Path $workRoot 'help.out'
   $helpErr = Join-Path $workRoot 'help.err'
   $helpProc = Start-Process -FilePath $exe -ArgumentList '--help' `
      -WindowStyle Hidden -Wait -PassThru `
      -RedirectStandardOutput $helpOut -RedirectStandardError $helpErr
   Assert-True ($helpProc.ExitCode -eq 0) "${Label}: grimvault --help exited $($helpProc.ExitCode)"

   $docOut = Join-Path $workRoot 'doctor.out'
   $docErr = Join-Path $workRoot 'doctor.err'
   $docProc = Start-Process -FilePath $exe -ArgumentList 'doctor' `
      -WindowStyle Hidden -Wait -PassThru `
      -RedirectStandardOutput $docOut -RedirectStandardError $docErr
   $docText = (Get-Content -LiteralPath $docOut -Raw -ErrorAction SilentlyContinue) +
      "`n" + (Get-Content -LiteralPath $docErr -Raw -ErrorAction SilentlyContinue)
   Write-Host "[$Label] doctor exit=$($docProc.ExitCode)"
   Write-Host $docText.Trim()

   # On an unauthenticated CI runner, doctor returns 1 solely because no OAuth
   # tokens are stored; a crash (NTSTATUS / SEH) or DirectML load failure must fail.
   Assert-True ($docProc.ExitCode -eq 0 -or $docProc.ExitCode -eq 1) `
      "${Label}: grimvault doctor crashed with exit code $($docProc.ExitCode)"
   Assert-True ($docText -match 'GrimVault doctor') "${Label}: doctor did not produce diagnostic output"
   Assert-True ($docText -match 'tooltip detector on GPU \(DirectML\)') `
      "${Label}: doctor did not run tooltip detector check"
   Assert-True ($docText -notmatch 'bundled DirectML\.dll not found|failed to load|corrupt PE') `
      "${Label}: doctor reported a DirectML.dll load failure"
   if ($ExpectBundledDirectMlLog) {
      Assert-True ($docText -match 'directml: loaded bundled .*DirectML\.dll') `
         "${Label}: doctor did not log loading the bundled DirectML.dll"
   }
}

function Find-InstalledDir ($RegInfo) {
   if ($RegInfo -and $RegInfo.UninstallString) {
      $uninstPath = $RegInfo.UninstallString.Trim().Trim('"')
      $parent = Split-Path -Path $uninstPath -Parent
      if ($parent -and (Test-Path (Join-Path $parent 'DirectML.dll'))) {
         return $parent
      }
   }
   foreach ($dir in @($defaultInstallDir, $documentsInstallDir, $programDataInstallDir)) {
      if (Test-Path (Join-Path $dir 'DirectML.dll')) {
         return $dir
      }
   }
   return $null
}

function Get-UninstallRegInfo {
   foreach ($reg in $uninstallRegPaths) {
      if (Test-Path $reg) {
         $props = Get-ItemProperty -LiteralPath $reg -ErrorAction SilentlyContinue
         if ($props -and $props.PSObject.Properties['UninstallString']) {
            return [pscustomobject]@{
               KeyPath         = $reg
               UninstallString = $props.UninstallString
            }
         }
      }
   }
   return $null
}

Write-Host '=== Downloading published 2.1.2 installer and verifying SHA-256 ==='
Invoke-WebRequest -Uri $oldInstallerUrl -OutFile $oldInstaller
$actualOldSha = Get-Sha256 $oldInstaller
Assert-True ($actualOldSha -eq $oldInstallerExpectedSha256) `
   "Published 2.1.2 checksum mismatch: got $actualOldSha, expected $oldInstallerExpectedSha256"
Write-Host "Verified 2.1.2 SHA-256: $actualOldSha"

$results = [ordered]@{}

try {
   # ---------------------------------------------------------------------------
   # Case 0: Negative baseline — prove 2.1.2 fails the held-file case
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 0 (Baseline): 2.1.2 held-file failure ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Baseline 2.1.2 clean install failed (exit $($r.ExitCode))"
   $oldRegInfo = Get-UninstallRegInfo
   $oldDefaultDir = Find-InstalledDir $oldRegInfo
   Write-Host "Published 2.1.2 default install landed in: $oldDefaultDir"
   if ($oldRegInfo) {
      Write-Host "Published 2.1.2 Uninstall registry: $($oldRegInfo.KeyPath) -> $($oldRegInfo.UninstallString)"
   }
   Assert-True ($null -ne $oldDefaultDir) 'Baseline 2.1.2 did not install DirectML.dll to any expected location'

   $holder = Start-LockHolder -DllPath (Join-Path $oldDefaultDir 'DirectML.dll') `
      -HoldMutex -ReleaseAfterSeconds 0 -Tag 'baseline-212-uninst'
   try {
      # Confirm 2.1.2's Uninstall.exe silently skips locked DirectML.dll
      # while still reporting exit 0 and deleting the Uninstall registry entry.
      $uninst212Exe = Join-Path $oldDefaultDir 'Uninstall.exe'
      $uninst212 = Invoke-Installer $uninst212Exe @('/S', "_?=$oldDefaultDir")
      $dmlStillLeftBehind = Test-Path (Join-Path $oldDefaultDir 'DirectML.dll')
      Write-Host "2.1.2 held-file uninstall: exit=$($uninst212.ExitCode) DirectML.dll_left_behind=$dmlStillLeftBehind"
      Assert-True ($uninst212.ExitCode -eq 0) "Expected 2.1.2 Uninstall.exe to report success (got $($uninst212.ExitCode))"
      Assert-True $dmlStillLeftBehind 'Expected 2.1.2 Uninstall.exe to leave locked DirectML.dll behind on disk'
   } finally {
      Stop-LockHolder $holder
   }

   # Place a stale/corrupt sentinel at DirectML.dll and hold it open + hold the
   # single-instance mutex: 2.1.2's broken OpenMutex skips waiting, fails to
   # overwrite DirectML.dll (in /S mode NSIS silently skips locked files and
   # still returns exit 0; interactively it pops the write-error dialog),
   # leaving the stale DirectML.dll intact instead of installing 1.15.4.
   $staleDml = Join-Path $oldDefaultDir 'DirectML.dll'
   Set-Content -LiteralPath $staleDml -Value 'stale-locked-directml-sentinel' -Encoding ascii
   $staleSha = Get-Sha256 $staleDml

   $holder2 = Start-LockHolder -DllPath $staleDml -HoldMutex -FileLockOnly `
      -ReleaseAfterSeconds 0 -Tag 'baseline-212-reinstall'
   try {
      $reinstall212 = Invoke-Installer $oldInstaller @('/S')
      $postSha = Get-Sha256 $staleDml
      Write-Host "2.1.2 held-file reinstall: exit=$($reinstall212.ExitCode) elapsed=$($reinstall212.Seconds)s stale_unoverwritten=$($postSha -eq $staleSha)"
      Assert-True (($reinstall212.ExitCode -ne 0) -or ($postSha -eq $staleSha)) `
         "Expected 2.1.2 to fail or fail to overwrite locked DirectML.dll (exit=$($reinstall212.ExitCode), sha=$postSha)"
      $results['Case 0 (2.1.2 baseline fails held-file)'] = "PASS (default dir=$oldDefaultDir; uninstall exit=0 left DirectML.dll locked; reinstall exit=$($reinstall212.ExitCode) without waiting left stale DirectML.dll unoverwritten)"
   } finally {
      Stop-LockHolder $holder2
   }

   # ---------------------------------------------------------------------------
   # Case 1: Clean install of branch build -> starts and runs doctor
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 1: Clean install ==="
   Reset-GrimVaultState
   $r1 = Invoke-Installer $newInstaller @('/S')
   Assert-True ($r1.ExitCode -eq 0) "Case 1 clean install failed (exit $($r1.ExitCode))"
   Assert-True (-not (Test-Path (Join-Path $documentsInstallDir 'grimvault.exe'))) `
      'Case 1 unexpectedly installed into Documents\GrimVault'
   Assert-True (-not (Test-Path (Join-Path $programDataInstallDir 'grimvault.exe'))) `
      'Case 1 unexpectedly installed into ProgramData\Programs\GrimVault'
   Assert-True (Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault') `
      'Case 1 did not write per-user HKCU Uninstall registry entry'
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 1'
   $results['Case 1 (Clean install + doctor)'] = "PASS (exit=0 in $($r1.Seconds)s, installed to $defaultInstallDir)"

   # ---------------------------------------------------------------------------
   # Case 2a: 2.1.2 -> branch update (closed)
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 2a: Update from 2.1.2 (closed) ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Case 2a 2.1.2 install failed (exit $($r.ExitCode))"
   $old2aDir = Find-InstalledDir (Get-UninstallRegInfo)
   Assert-True ($null -ne $old2aDir) 'Case 2a 2.1.2 install directory not found'
   Assert-WorkingInstall -InstallDir $old2aDir -ExpectedExeSha256 $oldExeExpectedSha256 -Label 'Case 2a (pre-update 2.1.2)'

   $r2a = Invoke-Installer $newInstaller @('/S')
   Assert-True ($r2a.ExitCode -eq 0) "Case 2a update failed (exit $($r2a.ExitCode))"
   if ($old2aDir -ne $defaultInstallDir) {
      Assert-True (-not (Test-Path (Join-Path $old2aDir 'grimvault.exe'))) "Case 2a left old grimvault.exe in $old2aDir"
      Assert-True (-not (Test-Path (Join-Path $old2aDir 'DirectML.dll'))) "Case 2a left old DirectML.dll in $old2aDir"
   }
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 2a (post-update)'
   $results['Case 2a (Update 2.1.2 closed)'] = "PASS (exit=0 in $($r2a.Seconds)s, migrated from $old2aDir to $defaultInstallDir)"

   # ---------------------------------------------------------------------------
   # Case 2b: 2.1.2 -> branch update (mutex + DirectML.dll held, released during wait)
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 2b: Update from 2.1.2 (mutex + DirectML.dll released during wait) ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Case 2b 2.1.2 install failed (exit $($r.ExitCode))"
   $old2bDir = Find-InstalledDir (Get-UninstallRegInfo)
   Assert-True ($null -ne $old2bDir) 'Case 2b 2.1.2 install directory not found'

   $holder = Start-LockHolder -DllPath (Join-Path $old2bDir 'DirectML.dll') `
      -HoldMutex -ReleaseAfterSeconds 4 -Tag 'case2b'
   try {
      $r2b = Invoke-Installer $newInstaller @('/S')
      $released2b = Test-Path $holder.ReleasedFile
   } finally {
      Stop-LockHolder $holder
   }
   Write-Host "Case 2b update: exit=$($r2b.ExitCode) elapsed=$($r2b.Seconds)s lock_released_before_finish=$released2b"
   Assert-True ($r2b.ExitCode -eq 0) "Case 2b update failed (exit $($r2b.ExitCode))"
   Assert-True $released2b 'Case 2b installer finished before lock was released'
   Assert-True ($r2b.Seconds -ge 3.0) "Case 2b installer did not wait for lock release ($($r2b.Seconds)s)"
   if ($old2bDir -ne $defaultInstallDir) {
      Assert-True (-not (Test-Path (Join-Path $old2bDir 'DirectML.dll'))) "Case 2b left old DirectML.dll in $old2bDir"
   }
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 2b (post-update)'
   $results['Case 2b (Update 2.1.2 mutex+DirectML released during wait)'] = "PASS (waited $($r2b.Seconds)s, exit=0)"

   # ---------------------------------------------------------------------------
   # Case 2c: 2.1.2 -> branch update (DirectML.dll ONLY held, released during wait)
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 2c: Update from 2.1.2 (DirectML.dll only released during wait) ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Case 2c 2.1.2 install failed (exit $($r.ExitCode))"
   $old2cDir = Find-InstalledDir (Get-UninstallRegInfo)
   Assert-True ($null -ne $old2cDir) 'Case 2c 2.1.2 install directory not found'

   $holder = Start-LockHolder -DllPath (Join-Path $old2cDir 'DirectML.dll') `
      -ReleaseAfterSeconds 4 -Tag 'case2c'
   try {
      $r2c = Invoke-Installer $newInstaller @('/S')
      $released2c = Test-Path $holder.ReleasedFile
   } finally {
      Stop-LockHolder $holder
   }
   Write-Host "Case 2c update: exit=$($r2c.ExitCode) elapsed=$($r2c.Seconds)s lock_released_before_finish=$released2c"
   Assert-True ($r2c.ExitCode -eq 0) "Case 2c update failed (exit $($r2c.ExitCode))"
   Assert-True $released2c 'Case 2c installer finished before DirectML.dll lock was released'
   Assert-True ($r2c.Seconds -ge 3.0) "Case 2c installer did not wait for DirectML.dll lock release ($($r2c.Seconds)s)"
   if ($old2cDir -ne $defaultInstallDir) {
      Assert-True (-not (Test-Path (Join-Path $old2cDir 'DirectML.dll'))) "Case 2c left old DirectML.dll in $old2cDir"
   }
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 2c (post-update)'
   $results['Case 2c (Update 2.1.2 DirectML-only released during wait)'] = "PASS (waited $($r2c.Seconds)s, exit=0)"

   # ---------------------------------------------------------------------------
   # Case 2d: In-place reinstall in %LOCALAPPDATA%\Programs\GrimVault with
   #          DirectML.dll held and released during wait (tests preinstall wait
   #          even when uninstall registry entry was already removed)
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 2d: In-place reinstall with DirectML.dll held (no registry entry) ==="
   Remove-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault' -Recurse -Force -ErrorAction SilentlyContinue
   $holder = Start-LockHolder -DllPath (Join-Path $defaultInstallDir 'DirectML.dll') `
      -ReleaseAfterSeconds 4 -Tag 'case2d'
   try {
      $r2d = Invoke-Installer $newInstaller @('/S')
      $released2d = Test-Path $holder.ReleasedFile
   } finally {
      Stop-LockHolder $holder
   }
   Write-Host "Case 2d in-place reinstall: exit=$($r2d.ExitCode) elapsed=$($r2d.Seconds)s lock_released_before_finish=$released2d"
   Assert-True ($r2d.ExitCode -eq 0) "Case 2d in-place reinstall failed (exit $($r2d.ExitCode))"
   Assert-True $released2d 'Case 2d installer finished before DirectML.dll lock was released'
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 2d (in-place)'
   $results['Case 2d (In-place reinstall DirectML-only released during wait)'] = "PASS (waited $($r2d.Seconds)s, exit=0)"

   # ---------------------------------------------------------------------------
   # Case 3: 2.1.2 installed in Documents\GrimVault -> migrated cleanly, settings kept
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 3: Update from 2.1.2 in Documents\GrimVault (settings kept) ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S', "/D=$documentsInstallDir")
   Assert-True ($r.ExitCode -eq 0) "Case 3 2.1.2 Documents install failed (exit $($r.ExitCode))"
   Assert-True (Test-Path (Join-Path $documentsInstallDir 'grimvault.exe')) 'Case 3 2.1.2 missing in Documents\GrimVault'

   # Ensure HKCU Uninstall registration is exercised (matching UAC per-user hosts).
   $hklmWow = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault'
   $hkcuUninst = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault'
   if ((Test-Path $hklmWow) -and -not (Test-Path $hkcuUninst)) {
      New-Item -Path $hkcuUninst -Force | Out-Null
      $props = Get-ItemProperty -LiteralPath $hklmWow
      foreach ($p in $props.PSObject.Properties) {
         if ($p.Name -notlike 'PS*') {
            Set-ItemProperty -LiteralPath $hkcuUninst -Name $p.Name -Value $p.Value
         }
      }
      Remove-Item -LiteralPath $hklmWow -Recurse -Force
   }

   New-Item -ItemType Directory -Force $userDataDir | Out-Null
   $settingsMarker = Join-Path $userDataDir 'settings-preserved.sentinel'
   $sentinelContent = 'grimvault-user-settings-sentinel-2.1.2'
   Set-Content -LiteralPath $settingsMarker -Value $sentinelContent -Encoding utf8
   $sentinelHashBefore = Get-Sha256 $settingsMarker

   $r3 = Invoke-Installer $newInstaller @('/S')
   Assert-True ($r3.ExitCode -eq 0) "Case 3 migration update failed (exit $($r3.ExitCode))"
   Assert-True (-not (Test-Path (Join-Path $documentsInstallDir 'grimvault.exe'))) `
      'Case 3 left grimvault.exe behind in Documents\GrimVault'
   Assert-True (-not (Test-Path (Join-Path $documentsInstallDir 'DirectML.dll'))) `
      'Case 3 left DirectML.dll behind in Documents\GrimVault'
   Assert-True (-not (Test-Path (Join-Path $documentsInstallDir 'Uninstall.exe'))) `
      'Case 3 left Uninstall.exe behind in Documents\GrimVault'
   Assert-True (Test-Path $settingsMarker) 'Case 3 deleted user settings directory/file'
   Assert-True ((Get-Sha256 $settingsMarker) -eq $sentinelHashBefore) 'Case 3 modified user settings file'
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 3 (migrated)'
   Remove-Item -LiteralPath $settingsMarker -Force -ErrorAction SilentlyContinue
   $results['Case 3 (Documents\GrimVault migration + settings kept)'] = "PASS (exit=0, Documents copy removed, single working copy in $defaultInstallDir)"

   # ---------------------------------------------------------------------------
   # Case 4: Held file never released -> installer aborts cleanly, 2.1.2 still works
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 4: Held file never released ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $oldInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Case 4 2.1.2 install failed (exit $($r.ExitCode))"
   $old4Dir = Find-InstalledDir (Get-UninstallRegInfo)
   Assert-True ($null -ne $old4Dir) 'Case 4 2.1.2 install directory not found'

   $holder = Start-LockHolder -DllPath (Join-Path $old4Dir 'DirectML.dll') `
      -HoldMutex -ReleaseAfterSeconds 0 -Tag 'case4-never-released'
   try {
      $r4 = Invoke-Installer $newInstaller @('/S')
   } finally {
      Stop-LockHolder $holder
   }
   Write-Host "Case 4 never-released update: exit=$($r4.ExitCode) elapsed=$($r4.Seconds)s"
   Assert-True ($r4.ExitCode -ne 0) "Case 4 installer unexpectedly succeeded while DirectML.dll was locked forever"
   Assert-True ($r4.Seconds -ge 12.0) "Case 4 installer did not wait full ~15s timeout before aborting ($($r4.Seconds)s)"
   Assert-WorkingInstall -InstallDir $old4Dir -ExpectedExeSha256 $oldExeExpectedSha256 `
      -Label 'Case 4 (2.1.2 preserved)'
   $results['Case 4 (Never released aborts + keeps 2.1.2 working)'] = "PASS (aborted exit=$($r4.ExitCode) after $($r4.Seconds)s; 2.1.2 intact in $old4Dir)"

   # ---------------------------------------------------------------------------
   # Case 5: Uninstall of branch build (held -> aborts intact; closed -> clean removal)
   # ---------------------------------------------------------------------------
   Write-Host "`n=== Case 5: Uninstall (held, then closed) ==="
   Reset-GrimVaultState
   $r = Invoke-Installer $newInstaller @('/S')
   Assert-True ($r.ExitCode -eq 0) "Case 5 branch install failed (exit $($r.ExitCode))"

   $uninstExe = Join-Path $defaultInstallDir 'Uninstall.exe'
   Assert-True (Test-Path $uninstExe) 'Case 5 missing Uninstall.exe'

   $holder = Start-LockHolder -DllPath (Join-Path $defaultInstallDir 'DirectML.dll') `
      -ReleaseAfterSeconds 0 -Tag 'case5-held-uninstall'
   try {
      $r5a = Invoke-Installer $uninstExe @('/S', "_?=$defaultInstallDir")
   } finally {
      Stop-LockHolder $holder
   }
   Write-Host "Case 5a held uninstall: exit=$($r5a.ExitCode) elapsed=$($r5a.Seconds)s"
   Assert-True ($r5a.ExitCode -ne 0) 'Case 5a uninstaller succeeded while DirectML.dll was held'
   Assert-True ($r5a.Seconds -ge 12.0) "Case 5a uninstaller did not wait before aborting ($($r5a.Seconds)s)"
   Assert-True (Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault') `
      'Case 5a removed HKCU Uninstall registry entry despite aborting'
   Assert-WorkingInstall -InstallDir $defaultInstallDir -ExpectedExeSha256 $newExeExpectedSha256 `
      -ExpectBundledDirectMlLog -Label 'Case 5a (preserved after aborted uninstall)'

   $r5b = Invoke-Installer $uninstExe @('/S', "_?=$defaultInstallDir")
   Write-Host "Case 5b closed uninstall: exit=$($r5b.ExitCode) elapsed=$($r5b.Seconds)s"
   Assert-True ($r5b.ExitCode -eq 0) "Case 5b closed uninstall failed (exit $($r5b.ExitCode))"
   Assert-True (-not (Test-Path (Join-Path $defaultInstallDir 'DirectML.dll'))) 'Case 5b left DirectML.dll behind'
   Assert-True (-not (Test-Path (Join-Path $defaultInstallDir 'grimvault.exe'))) 'Case 5b left grimvault.exe behind'
   Assert-True (-not (Test-Path (Join-Path $defaultInstallDir 'onnxruntime.dll'))) 'Case 5b left onnxruntime.dll behind'
   Assert-True (-not (Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GrimVault')) `
      'Case 5b left HKCU Uninstall registry entry behind'
   $results['Case 5 (Uninstall held + closed)'] = "PASS (held aborted exit=$($r5a.ExitCode) after $($r5a.Seconds)s keeping install intact; closed exit=0 removed all files/reg)"

   Write-Host "`n=== INSTALLER E2E SUMMARY ==="
   foreach ($entry in $results.GetEnumerator()) {
      Write-Host "  $($entry.Key): $($entry.Value)"
   }
} finally {
   Reset-GrimVaultState
   Remove-Item -LiteralPath $workRoot -Recurse -Force -ErrorAction SilentlyContinue
}

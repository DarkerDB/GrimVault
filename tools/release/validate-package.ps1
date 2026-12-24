param (
   [Parameter (Mandatory)]
   [string] $Installer,
   [string] $PayloadDirectory
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

Add-Type -AssemblyName System.Drawing

function Get-IconHash ([string] $Path) {
   $icon = [Drawing.Icon]::ExtractAssociatedIcon($Path)
   if (-not $icon) {
      throw "No Windows icon resource: $Path"
   }

   $bitmap = $icon.ToBitmap()
   $stream = [IO.MemoryStream]::new()
   $sha = [Security.Cryptography.SHA256]::Create()
   try {
      $bitmap.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
      return [BitConverter]::ToString($sha.ComputeHash($stream.ToArray())).Replace('-', '')
   } finally {
      $sha.Dispose()
      $stream.Dispose()
      $bitmap.Dispose()
      $icon.Dispose()
   }
}

$installerPath = (Resolve-Path $Installer).Path
$installerSignature = Get-AuthenticodeSignature $installerPath
if ($installerSignature.Status -ne 'Valid') {
   throw "Installer is not signed: $($installerSignature.StatusMessage)"
}

$installerVersion = [Diagnostics.FileVersionInfo]::GetVersionInfo($installerPath)
if ($installerVersion.ProductName -ne 'GrimVault' -or
    $installerVersion.CompanyName -ne 'DarkerDB' -or
    $installerVersion.FileDescription -ne 'GrimVault Installer') {
   throw "Incorrect installer branding: $($installerVersion.CompanyName) / $($installerVersion.ProductName)"
}
$installerIconHash = Get-IconHash $installerPath

if ($PayloadDirectory) {
   $destination = (Resolve-Path $PayloadDirectory).Path
} else {
   $destination = Join-Path $env:RUNNER_TEMP 'grimvault-package-check'
   New-Item -ItemType Directory -Force $destination | Out-Null

   $process = Start-Process -FilePath $installerPath `
      -ArgumentList @('/S', "/D=$destination") `
      -WindowStyle Hidden -Wait -PassThru
   if ($process.ExitCode -ne 0) {
      throw "Silent install failed with exit code $($process.ExitCode)."
   }
}

$exe = Join-Path $destination 'grimvault.exe'
$directml = Join-Path $destination 'DirectML.dll'
$required = @(
   $exe,
   $directml,
   (Join-Path $destination 'onnxruntime.dll'),
   (Join-Path $destination 'onnxruntime_providers_shared.dll'),
   (Join-Path $destination 'licenses\DirectML.txt'),
   (Join-Path $destination 'licenses\ONNX-Runtime.txt'),
   (Join-Path $destination 'WinSparkle.dll'),
   (Join-Path $destination 'libcrypto-3-x64.dll'),
   (Join-Path $destination 'libssl-3-x64.dll'),
   (Join-Path $destination 'z.dll'),
   (Join-Path $destination 'msvcp140.dll'),
   (Join-Path $destination 'vcruntime140.dll'),
   (Join-Path $destination 'Qt6QuickLayouts.dll'),
   (Join-Path $destination 'models\tooltip-yolox-nano-416.onnx'),
   (Join-Path $destination 'qt.conf'),
   (Join-Path $destination 'plugins\platforms\qwindows.dll'),
   (Join-Path $destination 'web\augment.html')
)
foreach ($path in $required) {
   if (-not (Test-Path $path)) {
      throw "Installer omitted required file: $path"
   }
}

$directmlSignature = Get-AuthenticodeSignature $directml
if ($directmlSignature.Status -ne 'Valid') {
   throw "Bundled DirectML.dll does not have a valid signature: $($directmlSignature.StatusMessage)"
}
$directmlInfo = [Diagnostics.FileVersionInfo]::GetVersionInfo($directml)
if (-not $directmlInfo.FileVersion -or -not $directmlInfo.FileVersion.StartsWith('1.15.')) {
   throw "Unexpected bundled DirectML.dll version: '$($directmlInfo.FileVersion)'"
}

if (-not $PayloadDirectory) {
   $programRoots = @(
      [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs),
      [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonPrograms)
   ) | Where-Object { $_ } | Select-Object -Unique
   $shortcutPaths = @($programRoots | ForEach-Object {
      Join-Path $_ 'GrimVault\GrimVault.lnk'
   })
   $shortcutPath = $shortcutPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
   if (-not $shortcutPath) {
      throw "Installer omitted the Start Menu shortcut: $($shortcutPaths -join ', ')"
   }

   $shell = New-Object -ComObject WScript.Shell
   $shortcut = $shell.CreateShortcut($shortcutPath)
   $shortcutTarget = [IO.Path]::GetFullPath($shortcut.TargetPath)
   $expectedTarget = [IO.Path]::GetFullPath($exe)
   if (-not [string]::Equals($shortcutTarget, $expectedTarget,
         [StringComparison]::OrdinalIgnoreCase)) {
      throw "Start Menu shortcut targets '$shortcutTarget' instead of '$expectedTarget'."
   }

}

$exeSignature = Get-AuthenticodeSignature $exe
if ($exeSignature.Status -ne 'Valid') {
   throw "Installed GrimVault executable is not signed: $($exeSignature.StatusMessage)"
}

$version = [Diagnostics.FileVersionInfo]::GetVersionInfo($exe)
if ($version.ProductName -ne 'GrimVault' -or $version.CompanyName -ne 'DarkerDB') {
   throw "Incorrect executable branding: $($version.CompanyName) / $($version.ProductName)"
}

$exeIconHash = Get-IconHash $exe
if ($exeIconHash -ne $installerIconHash) {
   throw 'Installer and application icons do not match.'
}

$launch = Start-Process -FilePath $exe `
   -ArgumentList '--help' `
   -WindowStyle Hidden -Wait -PassThru
if ($launch.ExitCode -ne 0) {
   throw "Installed GrimVault failed to start with exit code $($launch.ExitCode)."
}

if (-not $PayloadDirectory) {
   # Exercise an in-place reinstall / update over the existing installation to
   # verify DirectML.dll and all binaries overwrite cleanly.
   $reinstall = Start-Process -FilePath $installerPath `
      -ArgumentList @('/S', "/D=$destination") `
      -WindowStyle Hidden -Wait -PassThru
   if ($reinstall.ExitCode -ne 0) {
      throw "Silent reinstall failed with exit code $($reinstall.ExitCode)."
   }
   if (-not (Test-Path $directml)) {
      throw "Silent reinstall omitted DirectML.dll: $directml"
   }
}

if ($PayloadDirectory) {
   Write-Host "Validated signed installer and staged payload (installation not exercised): $installerPath"
} else {
   Write-Host "Validated signed GrimVault installation: $installerPath"
}

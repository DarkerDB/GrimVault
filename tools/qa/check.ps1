<#
.SYNOPSIS
   Run the mandatory native regression gate and retain machine-readable evidence.
.EXAMPLE
   ./tools/qa/check.ps1 -BuildDirectory C:/build/grimvault
#>
[CmdletBinding()]
param (
   [Parameter(Mandatory)] [string] $BuildDirectory,
   [string] $OutputDirectory
)

$ErrorActionPreference = 'Stop'
$build = (Resolve-Path -LiteralPath $BuildDirectory).Path
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $build 'regression-results' }
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$output = (Resolve-Path -LiteralPath $OutputDirectory).Path
$listing = & ctest --test-dir $build --show-only=json-v1
if ($LASTEXITCODE -ne 0) { throw 'Cannot discover regression suites.' }
$registered = ($listing | ConvertFrom-Json).tests.name
foreach ($suite in @('grimvault_unit_tests', 'grimvault_renderer_tests', 'grimvault_e2e_tests')) {
   if ($suite -notin $registered) { throw "Required suite missing: $suite" }
}

# Developer filters and shards must never weaken the release gate.
$testEnvironment = @('GTEST_OUTPUT', 'GTEST_FILTER', 'GTEST_TOTAL_SHARDS', 'GTEST_SHARD_INDEX',
   'GTEST_SHARD_STATUS_FILE', 'GTEST_REPEAT', 'GTEST_FAIL_FAST', 'GTEST_LIST_TESTS')
$previous = @{}
foreach ($name in $testEnvironment) {
   $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
   Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
}
try {
   # A separate run directory prevents stale XML from satisfying a failed run.
   $run = Join-Path $output ([Guid]::NewGuid().ToString('N'))
   New-Item -ItemType Directory -Path $run | Out-Null
   [ordered]@{
      timestamp = (Get-Date).ToUniversalTime().ToString('o')
      passed = $false
      build = $build
      evidence = $run
      status = 'running'
   } | ConvertTo-Json | Set-Content -LiteralPath "$output/latest.json" -Encoding utf8
   $env:GTEST_OUTPUT = "xml:$run/"
   & ctest --test-dir $build --output-on-failure --output-junit "$run/ctest.xml"
   $testExit = $LASTEXITCODE
   $results = @()
   foreach ($suite in @('grimvault_unit_tests', 'grimvault_renderer_tests', 'grimvault_e2e_tests')) {
      $path = Join-Path $run "$suite.xml"
      if (-not (Test-Path -LiteralPath $path)) { throw "Missing test evidence: $suite" }
      [xml] $xml = Get-Content -Raw -LiteralPath $path
      if ([int]$xml.testsuites.tests -eq 0) { throw "Empty regression suite: $suite" }
      if ([int]$xml.testsuites.disabled -ne 0) { throw "Disabled regressions in $suite" }
      if ($suite -eq 'grimvault_e2e_tests' -and
         -not $xml.SelectSingleNode('//testcase[@classname="OcrReplay" and @name="RequiredPublicCorpusPreservesEveryRoll"]')) {
         throw 'Mandatory OCR replay was not executed.'
      }
      foreach ($group in $xml.testsuites.testsuite) {
         foreach ($case in $group.testcase) {
            if ($null -ne $case.SelectSingleNode('skipped') -and $case.name -ne 'LocalCapturedCorpusMatchesProductionOpenCv') {
               throw "Required regression skipped: $($group.name).$($case.name)"
            }
         }
      }
      $results += [ordered]@{
         suite = $suite
         tests = [int]$xml.testsuites.tests
         failures = [int]$xml.testsuites.failures
         skipped = [int]$xml.testsuites.disabled + @($xml.SelectNodes('//testcase/skipped')).Count
         seconds = [double]$xml.testsuites.time
      }
   }
   $summary = [ordered]@{
      timestamp = (Get-Date).ToUniversalTime().ToString('o')
      passed = $testExit -eq 0
      build = $build
      evidence = $run
      suites = $results
   }
   $summary | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$output/latest.json" -Encoding utf8
   $results | Format-Table
   if ($testExit -ne 0) { throw "Regression gate failed ($testExit). Evidence: $run" }
   Write-Host "Regression gate passed. Evidence: $output/latest.json"
} finally {
   foreach ($name in $testEnvironment) {
      if ($null -eq $previous[$name]) {
         Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
      } else {
         [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
      }
   }
}

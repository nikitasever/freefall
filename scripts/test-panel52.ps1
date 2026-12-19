$ErrorActionPreference="Stop"
$path=Join-Path $PSScriptRoot "freefall-windows.ps1"
$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($path,[ref]$null,[ref]$errors)
if ($errors.Count) { throw "$errors" }
foreach ($f in $ast.FindAll({param($item) $item -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -like "*52"},$true)) {
    . ([scriptblock]::Create($f.Extent.Text))
}
$script:rows52=@{}
$script:views52=@{}
$script:poolWorker=@{Unified=$true}
$script:isolatedJobs=@{1="document";2="pdf"}
$script:activeJobs=@{"1"=@{}}
$ConsentCheck=$ModeBackground=$ModeDrive=@{IsChecked=$true}
$script:isLiveActive=$true
$script:log52=@()
function Send-Isolated($m) { $script:log52+="u$($m.number)" }
function Send-ClientCommand($m) { $script:log52+=$m.text;return $true }
Set-Row52 "u1" "#1 document" "running" "first"
Set-Row52 "u2" "#2 pdf" "queued" "waiting"
Set-Row52 "d1" "Live" "queued" "next"
$old=$script:rows52.u1
foreach ($i in 1..8) { Set-Row52 "u1" "#1 document" "running" "step $i" }
if ($old.Log.Count -ne 4 -or $old.Log[0] -ne "step 5" -or $old.Log[-1] -ne "step 8") { throw "History" }
Set-Files52 u1 "../unsafe draw"
if ($old.Files.Count) { throw "Path" }
Set-Files52 u1 "Background-001122334455 draw"
if ($old.Files.Count -ne 2 -or $old.Files[0] -ne "Results/Background-001122334455/vector-live.png") { throw "Pair" }
Set-Files52 u2 "Background-001122334456 watch"
if ($script:rows52.u2.Files.Count -ne 1) { throw "Single" }
if ("edit" -notin @(Get-Actions52 u1 running "document" $true)) { throw "Edit" }
if ("pause" -in @(Get-Actions52 u10001 running "watch" $true)) { throw "Unsupported" }
if ("resume" -notin @(Get-Actions52 u1 paused "notes" $true)) { throw "Resume" }
Invoke-Action52 u1 cancel $old
Invoke-Action52 d1 next $script:rows52.d1
Set-Row52 u1 "" done ""
Set-Row52 u1 "#1 notes" queued "new"
Invoke-Action52 u1 cancel $old
if (($script:log52 -join "|") -ne "u1|/next 1") { throw "Stale action" }
Clear-Rows52 "u"
if ($script:rows52.Count -ne 1 -or !$script:rows52.d1) { throw "Session isolation" }
if ((Get-Left52 -1910 448 -1920 1920) -ne -1920) { throw "Left display" }
if ((Get-Left52 3800 448 1920 1920) -ne 3392) { throw "Right display" }
if ((Get-Left52 ([double]::NaN) 224 0 1280) -ne 528) { throw "Initial center" }
if ((Get-Left52 300 448 0 1280) -ne 76) { throw "Keep position" }
"Panel 52 OK"

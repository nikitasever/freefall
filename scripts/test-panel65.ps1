$ErrorActionPreference="Stop"
$ast=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'freefall-windows.ps1'),[ref]$null,[ref]$null)
foreach ($f in $ast.FindAll({param($item) $item -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -like "*65"},$true)) {
    . ([scriptblock]::Create($f.Extent.Text))
}
if ((Format-Step65 '@65 word 3' $false) -ne '→ Insert paragraph · 3') {throw 'EN'}
if ((Format-Step65 '@65 excel 2' $true) -ne '→ Запись строки · 2') {throw 'RU'}
if ((@(1..8 | ForEach-Object {Get-Accent65 "u$_"} | Sort-Object -Unique)).Count -ne 8) {throw 'palette'}
"Panel 65 OK"

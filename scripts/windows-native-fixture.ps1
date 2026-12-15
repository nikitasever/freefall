#requires -Version 5.1
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "Freefall Native Fixture"
$form.Name = "FreefallNativeFixture"
$form.Width = 420
$form.Height = 180
$form.StartPosition = "CenterScreen"

$query = New-Object System.Windows.Forms.TextBox
$query.Name = "FixtureQuery"
$query.AccessibleName = "Query"
$query.Text = "Jev"
$query.Left = 20
$query.Top = 20
$query.Width = 260
$form.Controls.Add($query)

$search = New-Object System.Windows.Forms.Button
$search.Name = "FixtureSearch"
$search.AccessibleName = "Search"
$search.Text = "Search"
$search.Left = 290
$search.Top = 18
$search.Width = 90
$form.Controls.Add($search)

$result = New-Object System.Windows.Forms.Label
$result.Name = "FixtureResult"
$result.AccessibleName = "Result"
$result.Text = "Ready"
$result.Left = 20
$result.Top = 65
$result.Width = 360
$form.Controls.Add($result)
$search.Add_Click({
    $result.Text = "Results for $($query.Text)"
}.GetNewClosure())

[System.Windows.Forms.Application]::Run($form)

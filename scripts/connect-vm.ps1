#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tool = Join-Path $env:ProgramFiles 'Oracle\VirtualBox\VBoxManage.exe'
if (-not (Test-Path -LiteralPath $tool)) { throw "Install Oracle VirtualBox in Program Files." }
$machines = @()
foreach ($line in (& $tool list vms)) {
    if ($line -match '^"(.+)" \{([a-fA-F0-9-]{36})\}$') {
        $machines += [pscustomobject]@{Name=$matches[1];Id=$matches[2]}
        Write-Host "$($machines.Count). $($matches[1])"
    }
}
if (-not $machines.Count) { throw "Create a dedicated Windows VM with Guest Additions first." }
$index = [int](Read-Host "Number of the dedicated powered-off VM")
if ($index -lt 1 -or $index -gt $machines.Count) { throw "Invalid VM" }
$machine = $machines[$index-1]
$slot = Read-Host "Unique slot (1-6)"
if ($slot -notmatch '^[1-6]$') { throw "Invalid slot" }
$info = & $tool showvminfo $machine.Id --machinereadable
if ($LASTEXITCODE -ne 0 -or $info -notcontains 'VMState="poweroff"') { throw "Power off the VM first." }
if ($info -match '^SharedFolderNameMachineMapping.*="Freefall"$') { throw "Already connected. Check existing shared folder in VirtualBox." }
$folder = Join-Path $root "VMs\$slot"
if (Test-Path -LiteralPath $folder) { throw "Slot reserved. Choose another slot." }
Write-Host "This gives $($machine.Name) read/write access ONLY to this new job folder: $folder"
if ((Read-Host "Type YES to add this VirtualBox shared folder") -cne "YES") { return }
[void][IO.Directory]::CreateDirectory($folder)
& $tool sharedfolder add $machine.Id --name Freefall --hostpath $folder
if ($LASTEXITCODE -ne 0) { throw "Could not add folder. Check VirtualBox settings." }
Write-Host "Ready. Start this VM and run start-vm-guest.cmd inside it."

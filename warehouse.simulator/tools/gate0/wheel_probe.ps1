param([Parameter(Mandatory=$true)][string]$Evidence)
$ErrorActionPreference = 'Stop'
& python -B "$PSScriptRoot\wheel_guard.py" $Evidence
exit $LASTEXITCODE

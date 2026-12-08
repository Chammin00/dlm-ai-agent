$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir) { $ScriptDir = $PSScriptRoot }
Set-Location -Path $ScriptDir

Write-Output "Starting Dell DLm AI Support Console at http://127.0.0.1:8000 ..."
python -m uvicorn web.server:app --host 127.0.0.1 --port 8000 --reload

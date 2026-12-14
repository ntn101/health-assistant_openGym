<#
.SYNOPSIS
    Daily compressed backup for Health Assistant (assistant-data/ + opengym/data/).
    Keeps the 14 newest archives in backups/.
#>
param(
    [string]$BackupDir = (Join-Path $PSScriptRoot "..\backups"),
    [int]$KeepCount = 14
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$ArchivePath = Join-Path $BackupDir "health-assistant-$Timestamp.zip"
$StagingDir = Join-Path $env:TEMP "ha-backup-$Timestamp"
New-Item -ItemType Directory -Force -Path $StagingDir | Out-Null

try {
    $AssistantData = Join-Path $RepoRoot "assistant-data"
    $OpenGymData = Join-Path $RepoRoot "opengym\data"

    if (Test-Path $AssistantData) {
        Copy-Item -Path $AssistantData -Destination (Join-Path $StagingDir "assistant-data") -Recurse -Force
    }
    if (Test-Path $OpenGymData) {
        Copy-Item -Path $OpenGymData -Destination (Join-Path $StagingDir "opengym-data") -Recurse -Force
    }

    Compress-Archive -Path (Join-Path $StagingDir "*") -DestinationPath $ArchivePath -Force
    Write-Output "Backup created: $ArchivePath"

    $OldBackups = Get-ChildItem -Path $BackupDir -Filter "health-assistant-*.zip" |
        Sort-Object LastWriteTime -Descending |
        Select-Object -Skip $KeepCount
    foreach ($file in $OldBackups) {
        Remove-Item -Path $file.FullName -Force
        Write-Output "Pruned old backup: $($file.Name)"
    }
}
finally {
    if (Test-Path $StagingDir) {
        Remove-Item -Path $StagingDir -Recurse -Force
    }
}

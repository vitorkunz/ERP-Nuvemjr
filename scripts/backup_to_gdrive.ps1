param(
    [string]$Database = "nuvemjr-test",
    [string]$BackupDir = "c:\Odoo ERP\backups\scheduled",
    [int]$RetentionDays = 30,
    [string]$ServiceAccountJson = $env:NUVEMJR_GDRIVE_SA_JSON,
    [string]$DriveFolderId = $env:NUVEMJR_GDRIVE_BACKUP_FOLDER_ID,
    [switch]$SkipDriveUpload,
    [switch]$RegisterScheduledTask,
    [string]$TaskTime = "03:00"
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PgDump = "C:\Program Files\Odoo 20.0.20261203\PostgreSQL\bin\pg_dump.exe"
$PythonExe = "C:\Program Files\Odoo 20.0.20261203\python\python.exe"
$UploadScript = Join-Path $PSScriptRoot "upload_backup_gdrive.py"
$FilestoreDir = Join-Path $RepoRoot "data_dir\filestore\$Database"

if ($RegisterScheduledTask) {
    $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Write-Error "Registrar tarefa agendada requer PowerShell executado como Administrador."
        exit 1
    }

    $taskName = "NuvemJr-Odoo-Backup"
    $scriptPath = $PSCommandPath
    $argParts = @(
        "-NoProfile",
        "-ExecutionPolicy Bypass",
        "-File `"$scriptPath`"",
        "-Database `"$Database`"",
        "-BackupDir `"$BackupDir`"",
        "-RetentionDays $RetentionDays"
    )
    if (-not [string]::IsNullOrWhiteSpace($ServiceAccountJson)) {
        $argParts += "-ServiceAccountJson `"$ServiceAccountJson`""
    }
    if (-not [string]::IsNullOrWhiteSpace($DriveFolderId)) {
        $argParts += "-DriveFolderId `"$DriveFolderId`""
    }
    if ($SkipDriveUpload) {
        $argParts += "-SkipDriveUpload"
    }

    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ($argParts -join " ")
    $trigger = New-ScheduledTaskTrigger -Daily -At $TaskTime
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host ">>> Tarefa agendada '$taskName' registrada diariamente as $TaskTime."
    exit 0
}

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Prefix = "nuvemjr-backup-$Database-$Timestamp"
$DumpFile = Join-Path $BackupDir "$Prefix.dump"
$FilestoreZip = Join-Path $BackupDir "$Prefix-filestore.zip"

$GeneratedFiles = @()

Write-Host ">>> Gerando dump PostgreSQL de '$Database' em $DumpFile..."
$env:PGPASSWORD = "odoopwd"
& $PgDump -h localhost -p 5432 -U odoo -F c -f $DumpFile $Database
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao executar pg_dump no banco '$Database' (exit $LASTEXITCODE)."
}
$GeneratedFiles += $DumpFile

if ((Test-Path $FilestoreDir) -and ((Get-ChildItem -Path $FilestoreDir -Recurse -File | Measure-Object).Count -gt 0)) {
    Write-Host ">>> Compactando filestore em $FilestoreZip..."
    Compress-Archive -Path (Join-Path $FilestoreDir "*") -DestinationPath $FilestoreZip -Force
    $GeneratedFiles += $FilestoreZip
} else {
    Write-Host ">>> Filestore vazio ou ausente em $FilestoreDir; pulando zip do filestore."
}

if ($RetentionDays -gt 0) {
    $Cutoff = (Get-Date).AddDays(-$RetentionDays)
    Get-ChildItem -Path $BackupDir -Filter "nuvemjr-backup-*" -File | Where-Object { $_.LastWriteTime -lt $Cutoff } | ForEach-Object {
        Write-Host ">>> Removendo backup local antigo: $($_.Name)"
        Remove-Item -Path $_.FullName -Force
    }
}

if ($SkipDriveUpload) {
    Write-Host ">>> Backup local concluido (-SkipDriveUpload ativo)."
    exit 0
}

$HasSa = (-not [string]::IsNullOrWhiteSpace($ServiceAccountJson)) -and (Test-Path $ServiceAccountJson)
$HasFolder = -not [string]::IsNullOrWhiteSpace($DriveFolderId)

if ($HasSa -and $HasFolder) {
    Write-Host ">>> Enviando backup para o Google Drive (folderId=$DriveFolderId)..."
    & $PythonExe $UploadScript --sa-json $ServiceAccountJson --folder-id $DriveFolderId --retention-days $RetentionDays @GeneratedFiles
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao enviar backup para o Google Drive (exit $LASTEXITCODE)."
    }
    Write-Host ">>> Backup local e envio ao Google Drive concluidos."
} else {
    Write-Host ">>> Backup local concluido."
    Write-Host ">>> Para ativar envio ao Google Drive, informe -ServiceAccountJson e -DriveFolderId (ou defina NUVEMJR_GDRIVE_SA_JSON e NUVEMJR_GDRIVE_BACKUP_FOLDER_ID)."
}

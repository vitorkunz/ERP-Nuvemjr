param(
    [string]$Database = "nuvemjr-test",
    [switch]$UpdateOnly
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$OdooConf = Join-Path $RepoRoot "odoo.conf"
$PythonExe = "C:\Program Files\Odoo 20.0.20261203\python\python.exe"
$OdooBin = "C:\Program Files\Odoo 20.0.20261203\server\odoo-bin"
$PgDump = "C:\Program Files\Odoo 20.0.20261203\PostgreSQL\bin\pg_dump.exe"
$BackupDir = Join-Path $RepoRoot "backups"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$BackupFile = Join-Path $BackupDir "$Database-$Timestamp.dump"

Write-Host ">>> Gerando backup de seguranca em $BackupFile..."
$env:PGPASSWORD = "odoopwd"
& $PgDump -h localhost -U odoo -F c -f $BackupFile $Database
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao executar pg_dump no banco $Database"
}

$Flag = if ($UpdateOnly) { "-u" } else { "-i" }
Write-Host ">>> Executando odoo-bin ($Flag nuvemjr_marketing_agency) no banco $Database..."
& $PythonExe $OdooBin -c $OdooConf -d $Database $Flag nuvemjr_marketing_agency --stop-after-init --log-level=info
if ($LASTEXITCODE -ne 0) {
    throw "Falha na instalacao/atualizacao do modulo nuvemjr_marketing_agency"
}

Write-Host ">>> Concluido com sucesso!"

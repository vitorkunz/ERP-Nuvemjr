param(
    [switch]$AllowListDb
)

$ErrorActionPreference = "Stop"

$IsAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $IsAdmin) {
    Write-Error "Este script precisa ser executado como Administrador. Abra o PowerShell como Administrador e execute novamente."
    exit 1
}

$ServiceConf = "C:\Program Files\Odoo 20.0.20261203\server\odoo.conf"
$PythonExe = "C:\Program Files\Odoo 20.0.20261203\python\python.exe"
$DataDir = "c:\Odoo ERP\data_dir"
$TargetFilestore = Join-Path $DataDir "filestore\nuvemjr-test"

Write-Host ">>> Parando servico odoo-server-20.0 antes da sincronizacao do filestore..."
Stop-Service -Name "odoo-server-20.0" -Force -ErrorAction SilentlyContinue
for ($i = 0; $i -lt 20; $i++) {
    $Svc = Get-Service -Name "odoo-server-20.0"
    if ($Svc.Status -eq "Stopped") { break }
    Start-Sleep -Seconds 1
}

New-Item -ItemType Directory -Force -Path $TargetFilestore | Out-Null

$CandidateFilestores = @(
    "C:\Windows\System32\config\systemprofile\AppData\Local\OpenERP S.A.\Odoo\filestore\nuvemjr-test",
    "C:\Windows\SysWOW64\config\systemprofile\AppData\Local\OpenERP S.A.\Odoo\filestore\nuvemjr-test",
    "C:\Windows\ServiceProfiles\LocalService\AppData\Local\OpenERP S.A.\Odoo\filestore\nuvemjr-test",
    "C:\Users\vkunz\AppData\Local\OpenERP S.A.\Odoo\filestore\nuvemjr-test"
)

foreach ($Src in $CandidateFilestores) {
    if (Test-Path $Src) {
        Write-Host ">>> Mesclando filestore de: $Src"
        $Files = Get-ChildItem -Path $Src -Recurse -File
        foreach ($File in $Files) {
            $RelPath = $File.FullName.Substring($Src.Length).TrimStart('\')
            $DestPath = Join-Path $TargetFilestore $RelPath
            $DestDir = Split-Path -Parent $DestPath
            if (-not (Test-Path $DestDir)) {
                New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
            }
            if ((-not (Test-Path $DestPath)) -or ($File.LastWriteTimeUtc -gt (Get-Item $DestPath).LastWriteTimeUtc)) {
                Copy-Item -Path $File.FullName -Destination $DestPath -Force
            }
        }
    }
}

Write-Host ">>> Garantindo permissoes em $DataDir para SYSTEM e Usuarios..."
& icacls $DataDir /grant "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)F" /T /Q | Out-Null

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$BackupConf = "$ServiceConf.bak-$Timestamp"
Copy-Item -Path $ServiceConf -Destination $BackupConf -Force
Write-Host ">>> Backup salvo em: $BackupConf"

$CandidateAddons = @(
    "C:\Program Files\Odoo 20.0.20261203\server\odoo\addons",
    "c:\Odoo ERP\custom_addons",
    "c:\Odoo ERP\vendor\muk_web",
    "c:\Odoo ERP\vendor\oca_server_ux",
    "c:\Odoo ERP\vendor\oca_server_backend",
    "c:\Odoo ERP\vendor\oca_reporting_engine",
    "c:\Odoo ERP\vendor\oca_account_financial_tools",
    "c:\Odoo ERP\vendor\oca_account_financial_reporting",
    "c:\Odoo ERP\vendor\oca_mis_builder",
    "c:\Odoo ERP\vendor\oca_contract",
    "c:\Odoo ERP\vendor\oca_account_reconcile",
    "c:\Odoo ERP\vendor\oca_bank_statement_import",
    "c:\Odoo ERP\vendor\oca_l10n_brazil",
    "c:\Odoo ERP\vendor\oca_social",
    "c:\Odoo ERP\vendor\oca_hr"
)
$ExistingAddons = $CandidateAddons | Where-Object { Test-Path $_ }
$NewAddonsPath = $ExistingAddons -join ","
$ListDbValue = if ($AllowListDb) { "True" } else { "False" }

$PyUpdateScript = @"
import configparser

conf_path = r'''$ServiceConf'''
cfg = configparser.RawConfigParser()
cfg.optionxform = str
with open(conf_path, 'r', encoding='utf-8-sig') as fh:
    cfg.read_file(fh)

if not cfg.has_section('options'):
    cfg.add_section('options')

cfg.set('options', 'data_dir', r'''$DataDir''')
cfg.set('options', 'addons_path', r'''$NewAddonsPath''')
cfg.set('options', 'proxy_mode', 'True')
cfg.set('options', 'list_db', '$ListDbValue')

for sec in cfg.sections():
    if sec != 'options':
        for bad_opt in ('proxy_mode', 'list_db', 'data_dir', 'addons_path'):
            if cfg.has_option(sec, bad_opt):
                cfg.remove_option(sec, bad_opt)

with open(conf_path, 'w', encoding='utf-8', newline='\r\n') as fh:
    cfg.write(fh)
"@

& $PythonExe -c $PyUpdateScript
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao atualizar $ServiceConf com Python configparser."
}
Write-Host ">>> addons_path, data_dir, proxy_mode e list_db atualizados na secao [options] (UTF-8 sem BOM) em $ServiceConf"

Write-Host ">>> Validando sintaxe do odoo.conf com Python..."
& $PythonExe -c "import configparser; p = configparser.RawConfigParser(); p.read(r'$ServiceConf', encoding='utf-8'); assert 'options' in p.sections(), 'Secao [options] ausente'; assert p.get('options', 'proxy_mode') == 'True', 'proxy_mode invalido'; assert p.get('options', 'list_db') == '$ListDbValue', 'list_db invalido'; assert 'oca_server_backend' in p.get('options', 'addons_path'), 'oca_server_backend ausente'; print('CONF_OK data_dir:', p.get('options', 'data_dir'), 'proxy_mode:', p.get('options', 'proxy_mode'), 'list_db:', p.get('options', 'list_db'))"
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao validar $ServiceConf com configparser."
}

Write-Host ">>> Verificando dependencias Python globais (brazilcep, tweepy, linkedin-api-client) para o servico SYSTEM..."
$RequiredGlobalPkgs = @(
    @{ Import = "brazilcep"; Pip = "brazilcep" },
    @{ Import = "tweepy"; Pip = "tweepy" },
    @{ Import = "linkedin_api"; Pip = "linkedin-api-client" }
)
$MissingPipPkgs = @()
foreach ($Pkg in $RequiredGlobalPkgs) {
    & $PythonExe -s -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$($Pkg.Import)') else 1)"
    if ($LASTEXITCODE -ne 0) {
        $MissingPipPkgs += $Pkg.Pip
    }
}
if ($MissingPipPkgs.Count -gt 0) {
    Write-Host ">>> Instalando dependencias globais ($($MissingPipPkgs -join ', ')) em $PythonExe..."
    $PrevErrPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $PythonExe -s -m pip install --no-user --disable-pip-version-check @MissingPipPkgs
        $PipExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $PrevErrPref
    }
    if ($PipExit -ne 0) {
        throw "Falha ao instalar dependencias globais ($($MissingPipPkgs -join ', ')) para o servico Windows."
    }
    & $PythonExe -s -c "import brazilcep, tweepy, linkedin_api; print('GLOBAL_PY_DEPS_OK')"
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao importar dependencias globais com python -s."
    }
}

Write-Host ">>> Iniciando servico odoo-server-20.0..."
Start-Service -Name "odoo-server-20.0"
Start-Sleep -Seconds 4
$Svc = Get-Service -Name "odoo-server-20.0"
Write-Host ">>> Status do servico: $($Svc.Status)"
if ($Svc.Status -ne "Running") {
    throw "O servico odoo-server-20.0 nao iniciou corretamente (Status: $($Svc.Status))."
}

Write-Host ">>> Verificando http://127.0.0.1:8069/web/login..."
$HttpOk = $false
for ($i = 0; $i -lt 20; $i++) {
    try {
        $Resp = Invoke-WebRequest -Uri "http://127.0.0.1:8069/web/login" -UseBasicParsing -TimeoutSec 5
        if ($Resp.StatusCode -eq 200) {
            Write-Host ">>> HTTP 200 OK! Acesse http://localhost:8069 (use Ctrl+Shift+R para limpar o cache do navegador)."
            $HttpOk = $true
            break
        }
    } catch {
        Start-Sleep -Seconds 1
    }
}
if (-not $HttpOk) {
    Write-Warning "Servico Running, mas http://127.0.0.1:8069/web/login ainda nao respondeu em 20s. Aguarde alguns segundos e recarregue no navegador."
}

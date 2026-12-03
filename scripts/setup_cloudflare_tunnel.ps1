param(
    [ValidateSet("Quick", "Named", "Check")]
    [string]$Mode = "Check",
    [string]$TunnelToken = "",
    [switch]$InstallService,
    [string]$TargetUrl = "http://localhost:8069",
    [switch]$InstallPythonDeps
)

$ErrorActionPreference = "Stop"

$PythonExe = "C:\Program Files\Odoo 20.0.20261203\python\python.exe"
$RequiredPackages = @("google-api-python-client", "google-auth", "ofxparse", "requests")

function Resolve-CloudflaredPath {
    $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $candidates = @(
        "C:\Program Files (x86)\cloudflared\cloudflared.exe",
        "C:\Program Files\cloudflared\cloudflared.exe"
    )
    foreach ($path in $candidates) {
        if (Test-Path $path) { return $path }
    }
    return $null
}

function Assert-Admin {
    $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Write-Error "Esta operacao requer PowerShell executado como Administrador."
        exit 1
    }
}

function Install-CloudflaredIfNeeded {
    $cfPath = Resolve-CloudflaredPath
    if ($cfPath) { return $cfPath }

    Write-Host ">>> cloudflared nao encontrado. Tentando instalar via winget..."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "winget nao encontrado. Instale manualmente em: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
    }

    & winget install --id Cloudflare.cloudflared -e --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao instalar cloudflared via winget (exit $LASTEXITCODE). Instale manualmente em: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
    }

    $cfPath = Resolve-CloudflaredPath
    if (-not $cfPath) {
        throw "cloudflared instalado, mas nao localizado no PATH atual. Abra um novo terminal e tente novamente."
    }
    return $cfPath
}

if ($InstallPythonDeps) {
    Assert-Admin
    if (-not (Test-Path $PythonExe)) {
        throw "Python do Odoo nao encontrado em $PythonExe"
    }
    Write-Host ">>> Instalando dependencias Python no ambiente do Odoo 20..."
    & $PythonExe -m pip install --upgrade @RequiredPackages
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao instalar pacotes Python no ambiente do Odoo."
    }
    Write-Host ">>> Dependencias Python instaladas com sucesso."
}

switch ($Mode) {
    "Check" {
        Write-Host "=== Status Infraestrutura Fase 0 ==="
        $cfPath = Resolve-CloudflaredPath
        if ($cfPath) {
            $cfVer = (& $cfPath --version 2>&1) -join " "
            Write-Host "[OK] cloudflared: $cfPath ($cfVer)"
        } else {
            Write-Host "[PENDENTE] cloudflared: nao instalado (rode com -Mode Quick ou -Mode Named, ou instale via winget install Cloudflare.cloudflared)"
        }

        $cfSvc = Get-Service -Name "cloudflared" -ErrorAction SilentlyContinue
        if ($cfSvc) {
            Write-Host "[OK] Servico Windows cloudflared: $($cfSvc.Status)"
        } else {
            Write-Host "[INFO] Servico Windows cloudflared: nao registrado"
        }

        $odooSvc = Get-Service -Name "odoo-server-20.0" -ErrorAction SilentlyContinue
        if ($odooSvc) {
            Write-Host "[OK] Servico Windows odoo-server-20.0: $($odooSvc.Status)"
        } else {
            Write-Host "[AVISO] Servico Windows odoo-server-20.0: nao encontrado"
        }

        try {
            $resp = Invoke-WebRequest -Uri "$TargetUrl/web/login" -UseBasicParsing -TimeoutSec 5
            Write-Host "[OK] Odoo HTTP ($TargetUrl/web/login): $($resp.StatusCode)"
        } catch {
            Write-Host "[AVISO] Odoo HTTP ($TargetUrl/web/login): inacessivel ($($_.Exception.Message))"
        }

        if (Test-Path $PythonExe) {
            $pipOut = & $PythonExe -m pip list --format=freeze 2>$null
            $installedNames = @{}
            foreach ($line in $pipOut) {
                $pkg = ($line -split "==")[0].ToLower()
                $installedNames[$pkg] = $line
            }
            foreach ($pkg in $RequiredPackages) {
                if ($installedNames.ContainsKey($pkg.ToLower())) {
                    Write-Host "[OK] Python pkg: $($installedNames[$pkg.ToLower()])"
                } else {
                    Write-Host "[PENDENTE] Python pkg ausente: $pkg (rode como Admin com -InstallPythonDeps)"
                }
            }
        } else {
            Write-Host "[ERRO] Python do Odoo nao encontrado em $PythonExe"
        }
    }

    "Quick" {
        $cfPath = Install-CloudflaredIfNeeded
        Write-Host ">>> Iniciando Cloudflare Quick Tunnel para $TargetUrl (URL temporaria, Ctrl+C para encerrar)..."
        & $cfPath tunnel --url $TargetUrl
    }

    "Named" {
        if ([string]::IsNullOrWhiteSpace($TunnelToken)) {
            throw "Para -Mode Named, informe -TunnelToken '<TOKEN_DO_TUNEL>' obtido no Cloudflare Zero Trust -> Networks -> Tunnels."
        }
        $cfPath = Install-CloudflaredIfNeeded
        if ($InstallService) {
            Assert-Admin
            Write-Host ">>> Instalando servico Windows do cloudflared com o TunnelToken informado..."
            & $cfPath service install $TunnelToken
            if ($LASTEXITCODE -ne 0) {
                throw "Falha ao instalar servico cloudflared (exit $LASTEXITCODE)."
            }
            Write-Host ">>> Servico cloudflared instalado e iniciado."
        } else {
            Write-Host ">>> Executando Named Tunnel em foreground para $TargetUrl (Ctrl+C para encerrar)..."
            & $cfPath tunnel run --token $TunnelToken
        }
    }
}

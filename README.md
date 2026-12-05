# ERP Nuvem Jr. — Odoo 20.0 Community

Configuracao como codigo do ERP da **Nuvem Jr.** (Empresa Junior de Consultoria em Marketing) sobre **Odoo 20.0 Community**.

## Estrutura do Projeto

- `custom_addons/nuvemjr_marketing_agency/` — Modulo principal de configuracao da Nuvem Jr. (diretorias, cargos, CRM, 7 templates de projeto, catalogo de servicos, templates de proposta, contratos recorrentes, DRE no MIS Builder e 1 fluxo `[Exemplo]`).
- `vendor/` — Modulos externos para Odoo 20.0:
  - `muk_web/` (`muk-it/odoo-modules` @ `20.0`) -> `muk_web_theme`
  - `oca_server_ux/` (`OCA/server-ux` @ `20.0`) -> `date_range`
  - `oca_reporting_engine/` (`OCA/reporting-engine` @ `20.0`) -> `report_xlsx`
  - `oca_account_financial_tools/` (`OCA/account-financial-tools` @ `20.0`) -> `account_usability`
  - `oca_account_financial_reporting/` (`OCA/account-financial-reporting` @ `20.0` + PR `#1584`) -> `account_tax_balance`, `account_financial_report`
  - `oca_mis_builder/` (`OCA/mis-builder` PR `#842` + PR `#853`) -> `mis_builder`, `mis_builder_budget`
  - `oca_contract/` (`OCA/contract` PR `#1566` + PR `#1568`) -> `contract`, `contract_sale`
  - `oca_product_attribute/` (`OCA/product-attribute` @ `20.0`) -> `uom_alias`
  - `oca_l10n_brazil/` (`OCA/l10n-brazil` @ `20.0` + PRs `#5256`, `#5247`, `#5261`, `#5262`) -> `l10n_br_base`, `l10n_br_coa`, `l10n_br_crm`, `l10n_br_fiscal`, `l10n_br_account`, `l10n_br_zip`, `l10n_br_cnpj_search`, `l10n_br_crm_cnpj_search`
- `odoo.conf` — Configuracao local com todos os `addons_path` para CLI (`odoo-bin`).
- `scripts/install_nuvemjr.ps1` — Faz backup via `pg_dump` e instala/atualiza o modulo `nuvemjr_marketing_agency`.
- `scripts/update_odoo_service_conf.ps1` — Atualiza o `odoo.conf` do servico Windows `odoo-server-20.0` (requer PowerShell como Administrador).

## Ativando no Servico Windows (`http://localhost:8069`)

Abra o **PowerShell como Administrador** e execute:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
& "c:\Odoo ERP\scripts\update_odoo_service_conf.ps1"
```

## Atualizando o Modulo Customizado

```powershell
& "c:\Odoo ERP\scripts\install_nuvemjr.ps1" -UpdateOnly
```

## Fase 0 — Acesso Remoto (Cloudflare Tunnel) e Backups

1. **Aplicar `proxy_mode = True` e `list_db = False` no serviço Windows** (PowerShell como Administrador):

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
& "c:\Odoo ERP\scripts\update_odoo_service_conf.ps1"
```

2. **Instalar dependências Python e verificar infraestrutura** (PowerShell como Administrador para `-InstallPythonDeps`):

```powershell
& "c:\Odoo ERP\scripts\setup_cloudflare_tunnel.ps1" -Mode Check -InstallPythonDeps
```

3. **Expor o Odoo via Cloudflare Tunnel para os diretores**:

```powershell
# Teste rápido com URL temporária:
& "c:\Odoo ERP\scripts\setup_cloudflare_tunnel.ps1" -Mode Quick

# Produção com domínio fixo + Cloudflare Access (em PowerShell como Administrador para instalar como serviço):
& "c:\Odoo ERP\scripts\setup_cloudflare_tunnel.ps1" -Mode Named -TunnelToken "<TOKEN_CLOUDFLARE>" -InstallService
```

4. **Backup diário do banco e filestore (local + Google Drive Shared Drive)**:

```powershell
# Backup local imediato:
& "c:\Odoo ERP\scripts\backup_to_gdrive.ps1" -SkipDriveUpload

# Backup + envio para Shared Drive (usando Service Account JSON):
& "c:\Odoo ERP\scripts\backup_to_gdrive.ps1" -ServiceAccountJson "C:\caminho\sa.json" -DriveFolderId "<ID_DA_PASTA_DRIVE>"

# Agendar backup diário às 03:00 (PowerShell como Administrador):
& "c:\Odoo ERP\scripts\backup_to_gdrive.ps1" -RegisterScheduledTask -ServiceAccountJson "C:\caminho\sa.json" -DriveFolderId "<ID_DA_PASTA_DRIVE>"
```

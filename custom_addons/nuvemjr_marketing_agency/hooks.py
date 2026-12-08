import base64
import logging
import unicodedata
from datetime import date
from dateutil.relativedelta import relativedelta

from odoo.tools.misc import file_open

_logger = logging.getLogger(__name__)


def _read_module_b64(rel_path):
    with file_open(f"nuvemjr_marketing_agency/{rel_path}", "rb") as fp:
        return base64.b64encode(fp.read()).decode("ascii")


def _apply_company_branding(env):
    """Configura logotipo, favicon, fundo halftone, cores, endereço e slogan da Nuvem Jr."""
    company = env.ref("base.main_company", raise_if_not_found=False) or env.company
    state_rs = env.ref("base.state_br_rs", raise_if_not_found=False)
    country_br = env.ref("base.br", raise_if_not_found=False)
    vals = {
        "name": "Nuvem Jr.",
        "logo": _read_module_b64("static/src/img/logo_full_color.png"),
        "favicon": _read_module_b64("static/src/img/favicon.png"),
        "appbar_image": _read_module_b64("static/src/img/wordmark_white.png"),
        "background_image": _read_module_b64("static/src/img/appsmenu_bg.png"),
        "primary_color": "#3080F9",
        "secondary_color": "#4172BC",
        "street2": "Prédio 74B, sala 3409",
        "city": "Santa Maria",
        "state_id": state_rs.id if state_rs else False,
        "country_id": country_br.id if country_br else False,
        "email": "contato@nuvemjr.com.br",
        "vat": "31.316.267/0001-16",
        "website": "https://nuvemjr.com.br",
        "report_header": "<p>Viva o novo. Experimente o inusitado!</p>",
        "report_footer": (
            "<p>Nuvem Jr. — Empresa Júnior de Comunicação Social da UFSM | "
            "Viva o novo. Experimente o inusitado!</p>"
        ),
    }
    if "street_name" in company._fields:
        santa_maria = env.ref("l10n_br_base.city_4316907", raise_if_not_found=False)
        vals.update(
            {
                "street_name": "Av. Roraima",
                "street_number": "1000",
                "district": "Camobi",
                "zip": "97105-900",
            }
        )
        if santa_maria and "city_id" in company._fields:
            vals["city_id"] = santa_maria.id
    else:
        vals["street"] = "Av. Roraima, 1000 — Camobi"
    for field_name, val in (
        ("social_linkedin", "https://linkedin.com/company/nuvemjr"),
        ("social_instagram", "https://instagram.com/nuvemjr"),
    ):
        if field_name in company._fields:
            vals[field_name] = val
    company.sudo().write(vals)


def _apply_muk_colors(env):
    """Aplica os tokens de cor Nuvem Jr. no muk_web_colors (Light & Dark)."""
    editor = env["muk_web_colors.color_assets_editor"].sudo()
    light_url, light_bundle, _ = env["res.config.settings"].COLOR_ASSETS["light"]
    dark_url, dark_bundle, _ = env["res.config.settings"].COLOR_ASSETS["dark"]

    editor.write_colors(
        light_url,
        light_bundle,
        {
            "color_brand": "#3080F9",
            "color_primary": "#4172BC",
            "color_success": "#16A34A",
            "color_info": "#3080F9",
            "color_warning": "#FFE327",
            "color_danger": "#F52A95",
        },
    )
    editor.write_colors(
        dark_url,
        dark_bundle,
        {
            "color_brand": "#3080F9",
            "color_primary": "#3080F9",
            "color_success": "#22C55E",
            "color_info": "#3080F9",
            "color_warning": "#FFE327",
            "color_danger": "#F52A95",
        },
    )


def _repair_app_menu_icons(env):
    """Regenera web_icon_data de todos os menus de apps para o filestore unificado."""
    Menu = env["ir.ui.menu"].sudo()
    Attachment = env["ir.attachment"].sudo()
    menus = Menu.with_context(active_test=False).search([("web_icon", "!=", False)])
    for menu in menus:
        icon_data = menu._compute_web_icon_data(menu.web_icon)
        if not icon_data:
            continue
        existing_atts = Attachment.search(
            [
                ("res_model", "=", "ir.ui.menu"),
                ("res_field", "=", "web_icon_data"),
                ("res_id", "=", menu.id),
            ]
        )
        if existing_atts:
            existing_atts.write({"raw": icon_data.content})
        else:
            menu.write({"web_icon_data": icon_data})
    env.transaction.invalidate_ormcache()


def apply_nuvemjr_branding_and_icons(env):
    _apply_company_branding(env)
    _apply_muk_colors(env)
    _repair_app_menu_icons(env)


def _configure_crm_stages(env):
    """Alinha o funil CRM de consultoria preservando etapas padrão existentes."""
    stage_model = env["crm.stage"]

    stage_mapping = [
        ("crm.stage_lead1", "Novo Lead", 1, False),
        ("crm.stage_lead2", "Reunião de Diagnóstico", 2, False),
        ("crm.stage_lead3", "Proposta Enviada / Negociação", 4, False),
        ("crm.stage_lead4", "Ganho", 5, True),
    ]
    for xmlid, new_name, seq, is_won in stage_mapping:
        stage = env.ref(xmlid, raise_if_not_found=False)
        if stage:
            stage.with_context(lang="pt_BR").write(
                {"name": new_name, "sequence": seq, "is_won": is_won}
            )

    elaboration = env.ref(
        "nuvemjr_marketing_agency.crm_stage_elaboracao_proposta",
        raise_if_not_found=False,
    )
    if not elaboration:
        existing = stage_model.search(
            [("name", "=", "Elaboração de Proposta")], limit=1
        )
        if not existing:
            existing = stage_model.with_context(lang="pt_BR").create(
                {
                    "name": "Elaboração de Proposta",
                    "sequence": 3,
                    "is_won": False,
                }
            )
        env["ir.model.data"].sudo().create(
            {
                "name": "crm_stage_elaboracao_proposta",
                "module": "nuvemjr_marketing_agency",
                "model": "crm.stage",
                "res_id": existing.id,
                "noupdate": True,
            }
        )


def _link_service_income_account(env):
    """Vincula a conta de receita de serviços (3.01.01.01.01.06) aos produtos Nuvem Jr."""
    company = env.ref("base.main_company", raise_if_not_found=False) or env.company
    Account = env["account.account"].with_company(company)
    income_account = Account.search([("code", "=", "3.01.01.01.01.06")], limit=1)
    if not income_account:
        income_account = Account.search(
            [("account_type", "=", "income")], order="code asc", limit=1
        )
    if not income_account:
        return

    product_xmlids = [
        "nuvemjr_marketing_agency.product_prod_redes_sociais",
        "nuvemjr_marketing_agency.product_prod_trafego_pago",
        "nuvemjr_marketing_agency.product_prod_cobertura_realtime",
        "nuvemjr_marketing_agency.product_prod_gestao_eventos",
        "nuvemjr_marketing_agency.product_prod_branding",
        "nuvemjr_marketing_agency.product_prod_design_avulso",
        "nuvemjr_marketing_agency.product_prod_capacitacao_foto_video",
    ]
    for xmlid in product_xmlids:
        prod = env.ref(xmlid, raise_if_not_found=False)
        if prod:
            prod.product_tmpl_id.with_company(company).write(
                {"property_account_income_id": income_account.id}
            )


def _setup_date_ranges_and_dre_instance(env):
    """Gera intervalos de data do ano corrente e uma instância pronta da DRE."""
    company = env.ref("base.main_company", raise_if_not_found=False) or env.company
    today = date.today()
    year = today.year

    fiscal_type = env.ref(
        "nuvemjr_marketing_agency.date_range_type_exercicio_fiscal",
        raise_if_not_found=False,
    )
    month_type = env.ref(
        "nuvemjr_marketing_agency.date_range_type_mes",
        raise_if_not_found=False,
    )
    DateRange = env["date.range"].sudo()

    year_range = False
    if fiscal_type:
        year_name = f"Exercício {year}"
        year_range = DateRange.search(
            [
                ("type_id", "=", fiscal_type.id),
                ("name", "=", year_name),
                ("company_id", "=", company.id),
            ],
            limit=1,
        )
        if not year_range:
            year_range = DateRange.create(
                {
                    "name": year_name,
                    "type_id": fiscal_type.id,
                    "date_start": date(year, 1, 1),
                    "date_end": date(year, 12, 31),
                    "company_id": company.id,
                }
            )

    if month_type:
        for m in range(1, 13):
            start = date(year, m, 1)
            end = start + relativedelta(months=1, days=-1)
            m_name = f"{year}-{m:02d}"
            exists = DateRange.search(
                [
                    ("type_id", "=", month_type.id),
                    ("name", "=", m_name),
                    ("company_id", "=", company.id),
                ],
                limit=1,
            )
            if not exists:
                DateRange.create(
                    {
                        "name": m_name,
                        "type_id": month_type.id,
                        "date_start": start,
                        "date_end": end,
                        "company_id": company.id,
                    }
                )

    dre_report = env.ref(
        "nuvemjr_marketing_agency.mis_report_dre_nuvemjr",
        raise_if_not_found=False,
    )
    if dre_report and year_range:
        MisInstance = env["mis.report.instance"].sudo()
        inst_name = f"DRE Gerencial Nuvem Jr. — {year}"
        inst = MisInstance.search([("name", "=", inst_name)], limit=1)
        if not inst:
            MisInstance.create(
                {
                    "name": inst_name,
                    "report_id": dre_report.id,
                    "company_id": company.id,
                    "target_move": "posted",
                    "period_ids": [
                        (
                            0,
                            0,
                            {
                                "name": f"Acumulado {year}",
                                "mode": "fix",
                                "date_range_id": year_range.id,
                                "manual_date_from": year_range.date_start,
                                "manual_date_to": year_range.date_end,
                                "sequence": 10,
                            },
                        ),
                        (
                            0,
                            0,
                            {
                                "name": "Mês Atual",
                                "mode": "relative",
                                "type": "m",
                                "offset": 0,
                                "duration": 1,
                                "sequence": 20,
                            },
                        ),
                    ],
                }
            )


def _setup_project_groups(env):
    """Garante grupos avançados de projeto ativos no usuário interno padrão."""
    base_user_group = env.ref("base.group_user", raise_if_not_found=False)
    if not base_user_group:
        return
    group_xmlids = [
        "project.group_project_milestone",
        "project.group_project_task_dependencies",
        "project.group_project_recurring_tasks",
    ]
    groups = [env.ref(x, raise_if_not_found=False) for x in group_xmlids]
    group_ids = [g.id for g in groups if g]
    if group_ids:
        base_user_group.sudo().write({"implied_ids": [(4, gid) for gid in group_ids]})


def _setup_demo_timesheet(env):
    """Lança 1 apontamento de horas de exemplo na tarefa demonstrativa."""
    task = env.ref(
        "nuvemjr_marketing_agency.demo_proj_task_1", raise_if_not_found=False
    )
    project = env.ref(
        "nuvemjr_marketing_agency.demo_project_cafe_serra", raise_if_not_found=False
    )
    if not task or not project:
        return

    Employee = env["hr.employee"].sudo()
    employee = Employee.search(
        [("user_id.login", "=", "vitor.kunz@nuvemjr.com.br")], limit=1
    ) or Employee.search([], limit=1)
    if not employee:
        user = env["res.users"].sudo().search(
            [("login", "=", "vitor.kunz@nuvemjr.com.br")], limit=1
        ) or env.ref("base.user_admin", raise_if_not_found=False)
        dept = env.ref(
            "nuvemjr_marketing_agency.hr_dept_presidencia", raise_if_not_found=False
        )
        job = env.ref(
            "nuvemjr_marketing_agency.hr_job_diretor", raise_if_not_found=False
        )
        employee = Employee.create(
            {
                "name": user.name if user else "Membro Diretoria Nuvem Jr.",
                "user_id": user.id if user else False,
                "department_id": dept.id if dept else False,
                "job_id": job.id if job else False,
                "work_email": user.login if user else False,
            }
        )

    AnalyticLine = env["account.analytic.line"].sudo()
    demo_name = "[Exemplo] Imersão e entrevista de briefing com cliente"
    exists = AnalyticLine.search(
        [("task_id", "=", task.id), ("name", "=", demo_name)], limit=1
    )
    if not exists:
        AnalyticLine.create(
            {
                "name": demo_name,
                "project_id": project.id,
                "task_id": task.id,
                "employee_id": employee.id,
                "unit_amount": 4.0,
                "date": date.today(),
            }
        )


def _write_translated(record, vals, langs):
    """Grava campos traduzíveis no idioma base e nos idiomas ativos."""
    for lang_code in langs:
        record.with_context(lang=lang_code).write(vals)


def _configure_website_menus(env, website, langs):
    """Configura o menu superior oficial da Nuvem Jr. preservando vínculos nativos."""
    top_menu = website.menu_id
    if not top_menu:
        return
    Menu = env["website.menu"].sudo()
    specs = [
        ("/", "Início", 10, ("/",)),
        ("/web/login", "Login no Portal", 20, ("/web/login", "/my/projects")),
        ("/event", "Eventos", 30, ("/event",)),
        ("/jobs", "Processo Seletivo", 40, ("/jobs",)),
    ]
    children = Menu.search([("parent_id", "=", top_menu.id)])
    for url, label, seq, match_urls in specs:
        existing = children.filtered(
            lambda m: m.url in match_urls or (m.page_id and m.page_id.url in match_urls)
        )[:1]
        if existing:
            write_vals = {"sequence": seq}
            if not existing.page_id and existing.url != url:
                write_vals["url"] = url
            existing.write(write_vals)
            _write_translated(existing, {"name": label}, langs)
        else:
            menu = Menu.create(
                {
                    "name": label,
                    "url": url,
                    "parent_id": top_menu.id,
                    "website_id": website.id,
                    "sequence": seq,
                }
            )
            _write_translated(menu, {"name": label}, langs)


def apply_nuvemjr_website_setup(env):
    """Configura Website Builder (paleta, fontes, menus, homepage e opções) da Nuvem Jr."""
    Website = env["website"].sudo()
    website = Website.search([], order="sequence, id", limit=1)
    if not website:
        return

    langs = ["en_US"] + [
        code
        for code in env["res.lang"].sudo().search([]).mapped("code")
        if code != "en_US"
    ]

    website_vals = {
        "name": "Nuvem Jr.",
        "logo": _read_module_b64("static/src/img/wordmark_white.png"),
        "favicon": _read_module_b64("static/src/img/favicon.png"),
        "configurator_done": True,
        "homepage_url": False,
    }
    for field_name, val in (
        ("social_linkedin", "https://linkedin.com/company/nuvemjr"),
        ("social_instagram", "https://instagram.com/nuvemjr"),
    ):
        if field_name in website._fields:
            website_vals[field_name] = val
    website.write(website_vals)

    website_assets = env["website.assets"].sudo().with_context(website_id=website.id)
    website_assets.make_scss_customization(
        "/website/static/src/scss/options/user_values.scss",
        {
            "color-palettes-name": "'nuvemjr-dark'",
            "font": "'Poppins'",
            "headings-font": "'Sora'",
            "navbar-font": "'Sora'",
            "buttons-font": "'Poppins'",
            "header-links-style": "'border-bottom'",
            "btn-border-radius": "8px",
            "btn-border-radius-lg": "8px",
        },
    )

    _configure_website_menus(env, website, langs)

    website_env = env["website"].sudo().with_context(website_id=website.id)
    view_options = [
        ("website.header_text_element", False),
        ("website_event.opt_events_list_columns", True),
        ("website_event.opt_events_list_cards", True),
        ("website_hr_recruitment.job_right_side_bar", False),
    ]
    for xmlid, is_active in view_options:
        view = website_env.viewref(xmlid, raise_if_not_found=False)
        if view:
            view.with_context(website_id=website.id, active_test=False).write(
                {"active": is_active}
            )

    empty_asset_atts = env["ir.attachment"].sudo().search(
        [
            ("url", "like", "/web/assets/%"),
            ("type", "=", "binary"),
            ("file_size", "=", 0),
        ]
    )
    if empty_asset_atts:
        empty_asset_atts.unlink()

    homepage_view = website_env.viewref("website.homepage", raise_if_not_found=False)
    if homepage_view:
        homepage_arch = (
            '<t name="Home" t-name="website.homepage">\n'
            '    <t t-call="website.layout" pageName.f="homepage">\n'
            '        <div id="wrap" class="oe_structure oe_empty">\n'
            '            <t t-snippet-call="nuvemjr_marketing_agency.s_nuvemjr_portal_hero"/>\n'
            "        </div>\n"
            "    </t>\n"
            "</t>"
        )
        for lang_code in langs:
            homepage_view.with_context(website_id=website.id, lang=lang_code).write(
                {"arch": homepage_arch}
            )


def _configure_app_menu_order(env):
    """Define a sequência padrão dos apps na sidebar e na grid de seleção."""
    menu_sequences = [
        # 5 primeiros
        ("mail.menu_root_discuss", 10),
        ("calendar.mail_menu_calendar", 20),
        ("project_todo.menu_todo_todos", 30),
        ("contacts.menu_contacts", 40),
        ("spreadsheet_dashboard.spreadsheet_dashboard_menu_root", 50),
        # Comercial, Projetos e Financeiro
        ("crm.crm_menu_root", 60),
        ("sale.sale_menu_root", 70),
        ("project.menu_main_pm", 80),
        ("hr_timesheet.timesheet_menu_root", 90),
        ("account.menu_finance", 100),
        ("subscription_oca.sale_subscription_root", 105),
        # Pessoas / Gente & Gestão
        ("hr.menu_hr_root", 120),
        ("hr_recruitment.menu_hr_recruitment_root", 130),
        ("hr_appraisal_oca.menu_hr_appraisal_root", 140),
        # Site, Marketing e Eventos
        ("website.menu_website_configuration", 150),
        ("mass_mailing.mass_mailing_menu_root", 160),
        ("event.event_main_menu", 170),
        ("survey.menu_surveys", 180),
        ("utm.menu_link_tracker_root", 190),
        # Por último
        ("base.menu_management", 500),
        ("base.menu_administration", 550),
        ("base.menu_tests", 1000),
    ]
    for xmlid, seq in menu_sequences:
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu:
            menu.sudo().write({"sequence": seq})
    env.transaction.invalidate_ormcache()


def ensure_offboarding_master_data(env):
    """Garante departamentos, cargos e motivos de desligamento de EJ de forma idempotente."""
    IrModelData = env["ir.model.data"].sudo()
    Department = env["hr.department"].sudo()
    Job = env["hr.job"].sudo()
    Reason = env["hr.departure.reason"].sudo()

    def _ensure_xmlid_record(xmlid_name, model_name, search_domain, create_vals):
        full_xmlid = f"nuvemjr_marketing_agency.{xmlid_name}"
        rec = env.ref(full_xmlid, raise_if_not_found=False)
        if rec:
            return rec
        model = env[model_name].sudo()
        rec = model.search(search_domain, limit=1)
        if not rec:
            rec = model.with_context(lang="pt_BR").create(create_vals)
        IrModelData.create(
            {
                "name": xmlid_name,
                "module": "nuvemjr_marketing_agency",
                "model": model_name,
                "res_id": rec.id,
                "noupdate": True,
            }
        )
        return rec

    dept_conselho = _ensure_xmlid_record(
        "hr_dept_conselho",
        "hr.department",
        [("name", "=", "Conselho")],
        {"name": "Conselho"},
    )
    dept_alumni = _ensure_xmlid_record(
        "hr_dept_alumni",
        "hr.department",
        [("name", "=", "Alumni")],
        {"name": "Alumni"},
    )

    _ensure_xmlid_record(
        "hr_job_conselheiro",
        "hr.job",
        [("name", "=", "Conselheiro")],
        {
            "name": "Conselheiro",
            "department_id": dept_conselho.id,
            "description": (
                "<p>Conselheiro da Nuvem Jr. com acesso de acompanhamento estratégico "
                "somente leitura nos módulos de negócio e participação em discussões no Chatter/Discuss.</p>"
            ),
        },
    )
    _ensure_xmlid_record(
        "hr_job_alumni",
        "hr.job",
        [("name", "=", "Alumni")],
        {
            "name": "Alumni",
            "department_id": dept_alumni.id,
            "description": (
                "<p>Ex-membro egresso da Nuvem Jr. (Alumni), desligado da operação interna "
                "e mantido com acesso de Portal para eventos e histórico institucional.</p>"
            ),
        },
    )

    reasons = [
        ("hr_departure_reason_fim_gestao", "Fim de Gestão / Egresso", 1),
        ("hr_departure_reason_voluntario", "Desligamento Voluntário", 2),
        ("hr_departure_reason_compulsorio", "Desligamento Compulsório", 3),
        ("hr_departure_reason_conselho", "Transição para Conselho", 4),
    ]
    for xmlid_name, label, seq in reasons:
        _ensure_xmlid_record(
            xmlid_name,
            "hr.departure.reason",
            [("name", "=", label)],
            {"name": label, "sequence": seq},
        )


def _grant_conselheiro_submenus(env):
    """Libera visualização de submenus de negócio para a role Conselheiro (sem Configurações/Apps)."""
    conselheiro_group = env.ref(
        "nuvemjr_marketing_agency.group_nuvemjr_conselheiro",
        raise_if_not_found=False,
    )
    if not conselheiro_group:
        return

    excluded_root_xmlids = (
        "base.menu_management",
        "base.menu_administration",
        "base.menu_tests",
        "website.menu_website_configuration",
    )
    excluded_config_xmlids = (
        "account.menu_finance_configuration",
        "crm.crm_menu_config",
        "sale.menu_sale_config",
        "subscription_oca.sale_subscription_configuration_menu",
        "project.menu_project_config",
        "hr.menu_human_resources_configuration",
        "hr_recruitment.menu_hr_recruitment_configuration",
        "event.menu_event_configuration",
        "mass_mailing.mass_mailing_configuration",
        "survey.menu_surveys_configuration",
    )
    admin_only_groups = set()
    for grp_xmlid in ("base.group_system", "base.group_erp_manager", "base.group_no_one"):
        grp = env.ref(grp_xmlid, raise_if_not_found=False)
        if grp:
            admin_only_groups.add(grp.id)

    excluded_ids = set()
    Menu = env["ir.ui.menu"].sudo()
    for xmlid in excluded_root_xmlids + excluded_config_xmlids:
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu:
            excluded_ids.update(
                Menu.with_context(active_test=False)
                .search([("id", "child_of", menu.id)])
                .ids
            )

    business_roots = []
    for xmlid in (
        "mail.menu_root_discuss",
        "calendar.mail_menu_calendar",
        "project_todo.menu_todo_todos",
        "contacts.menu_contacts",
        "spreadsheet_dashboard.spreadsheet_dashboard_menu_root",
        "crm.crm_menu_root",
        "sale.sale_menu_root",
        "subscription_oca.sale_subscription_root",
        "project.menu_main_pm",
        "hr_timesheet.timesheet_menu_root",
        "account.menu_finance",
        "hr.menu_hr_root",
        "hr_recruitment.menu_hr_recruitment_root",
        "mass_mailing.mass_mailing_menu_root",
        "event.event_main_menu",
        "survey.menu_surveys",
        "utm.menu_link_tracker_root",
    ):
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu:
            business_roots.append(menu.id)

    if not business_roots:
        return

    candidate_menus = Menu.search(
        [
            ("id", "child_of", business_roots),
            ("id", "not in", list(excluded_ids)),
            ("group_ids", "!=", False),
        ]
    )
    for menu in candidate_menus:
        menu_group_ids = set(menu.group_ids.ids)
        # Mantém menus exclusivos de admin/técnicos ocultos para Conselheiro
        if menu_group_ids and menu_group_ids.issubset(admin_only_groups):
            continue
        if conselheiro_group.id not in menu_group_ids:
            menu.write({"group_ids": [(4, conselheiro_group.id)]})
    env.transaction.invalidate_ormcache()


def ensure_nuvemjr_roles_and_mappings(env):
    """Vincula de forma idempotente as roles aos Departamentos e Cargos da Nuvem Jr."""
    env["res.groups"].sudo()._apply_group_regular()

    admfin_role = env.ref("nuvemjr_marketing_agency.role_nuvemjr_adm_fin", raise_if_not_found=False)
    sales_menu_grp = env.ref("nuvemjr_marketing_agency.group_menu_sales", raise_if_not_found=False)
    if admfin_role and sales_menu_grp and sales_menu_grp not in admfin_role.implied_ids:
        admfin_role.sudo().write({"implied_ids": [(4, sales_menu_grp.id)]})

    contador_role = env.ref("nuvemjr_marketing_agency.role_nuvemjr_contador", raise_if_not_found=False)
    contador_grp = env.ref("nuvemjr_marketing_agency.group_nuvemjr_contador", raise_if_not_found=False)
    if not contador_role and contador_grp:
        contador_role = env["res.users.role"].sudo().search(
            [("name", "=", "Nuvem Jr. — Contador")], limit=1
        )
        if not contador_role:
            contador_role = env["res.users.role"].sudo().create(
                {
                    "name": "Nuvem Jr. — Contador",
                    "sequence": 100,
                    "comment": (
                        "Contador da Nuvem Jr.: acesso restrito aos módulos de Financeiro "
                        "(Contabilidade/DRE/Contratos) e Vendas."
                    ),
                    "implied_ids": [(6, 0, [contador_grp.id])],
                }
            )
        env["ir.model.data"].sudo().create(
            {
                "name": "role_nuvemjr_contador",
                "module": "nuvemjr_marketing_agency",
                "model": "res.users.role",
                "res_id": contador_role.id,
                "noupdate": True,
            }
        )

    dept_mappings = [
        ("nuvemjr_marketing_agency.hr_dept_comercial", "nuvemjr_marketing_agency.role_nuvemjr_comercial"),
        ("nuvemjr_marketing_agency.hr_dept_marketing", "nuvemjr_marketing_agency.role_nuvemjr_marketing"),
        ("nuvemjr_marketing_agency.hr_dept_projetos", "nuvemjr_marketing_agency.role_nuvemjr_projetos"),
        ("nuvemjr_marketing_agency.hr_dept_gestao_pessoas", "nuvemjr_marketing_agency.role_nuvemjr_gp"),
        ("nuvemjr_marketing_agency.hr_dept_adm_fin", "nuvemjr_marketing_agency.role_nuvemjr_adm_fin"),
        ("nuvemjr_marketing_agency.hr_dept_presidencia", "nuvemjr_marketing_agency.role_nuvemjr_diretoria"),
        ("nuvemjr_marketing_agency.hr_dept_conselho", "nuvemjr_marketing_agency.role_nuvemjr_conselheiro"),
        ("nuvemjr_marketing_agency.hr_dept_alumni", "nuvemjr_marketing_agency.role_nuvemjr_alumni"),
    ]
    for dept_xmlid, role_xmlid in dept_mappings:
        dept = env.ref(dept_xmlid, raise_if_not_found=False)
        role = env.ref(role_xmlid, raise_if_not_found=False)
        if dept and role and not dept.nuvemjr_role_id:
            dept.sudo().write({"nuvemjr_role_id": role.id})

    job_mappings = [
        ("nuvemjr_marketing_agency.hr_job_diretor", "nuvemjr_marketing_agency.role_nuvemjr_diretoria", True),
        ("nuvemjr_marketing_agency.hr_job_presidente", "nuvemjr_marketing_agency.role_nuvemjr_diretoria", True),
        ("nuvemjr_marketing_agency.hr_job_trainee", "nuvemjr_marketing_agency.role_nuvemjr_trainee", True),
        ("nuvemjr_marketing_agency.hr_job_conselheiro", "nuvemjr_marketing_agency.role_nuvemjr_conselheiro", True),
        ("nuvemjr_marketing_agency.hr_job_alumni", "nuvemjr_marketing_agency.role_nuvemjr_alumni", True),
    ]
    for job_xmlid, role_xmlid, exclusive in job_mappings:
        job = env.ref(job_xmlid, raise_if_not_found=False)
        role = env.ref(role_xmlid, raise_if_not_found=False)
        if job and role and not job.nuvemjr_role_id:
            job.sudo().write(
                {
                    "nuvemjr_role_id": role.id,
                    "nuvemjr_role_exclusive": exclusive,
                }
            )

    # Garante permissões do módulo Horizonte nas roles da Nuvem Jr. (idempotente para bancos existentes)
    horizonte_role_groups = [
        ("nuvemjr_marketing_agency.role_nuvemjr_diretoria", "nuvemjr_horizonte.group_horizonte_admin"),
        ("nuvemjr_marketing_agency.role_nuvemjr_comercial", "nuvemjr_horizonte.group_horizonte_contributor"),
        ("nuvemjr_marketing_agency.role_nuvemjr_marketing", "nuvemjr_horizonte.group_horizonte_contributor"),
        ("nuvemjr_marketing_agency.role_nuvemjr_projetos", "nuvemjr_horizonte.group_horizonte_contributor"),
        ("nuvemjr_marketing_agency.role_nuvemjr_gp", "nuvemjr_horizonte.group_horizonte_contributor"),
        ("nuvemjr_marketing_agency.role_nuvemjr_adm_fin", "nuvemjr_horizonte.group_horizonte_contributor"),
        ("nuvemjr_marketing_agency.role_nuvemjr_trainee", "nuvemjr_horizonte.group_horizonte_viewer"),
        ("nuvemjr_marketing_agency.role_nuvemjr_conselheiro", "nuvemjr_horizonte.group_horizonte_viewer"),
    ]
    for role_xmlid, grp_xmlid in horizonte_role_groups:
        role = env.ref(role_xmlid, raise_if_not_found=False)
        grp = env.ref(grp_xmlid, raise_if_not_found=False)
        if role and grp and grp not in role.implied_ids:
            role.sudo().write({"implied_ids": [(4, grp.id)]})

    # Garante permissões de Assinaturas e Avaliações nas roles da Nuvem Jr. (idempotente para bancos existentes)
    sub_app_role_groups = [
        ("nuvemjr_marketing_agency.role_nuvemjr_diretoria", "nuvemjr_marketing_agency.group_menu_subscriptions"),
        ("nuvemjr_marketing_agency.role_nuvemjr_diretoria", "hr_appraisal_oca.group_appraisal_hr_officer"),
        ("nuvemjr_marketing_agency.role_nuvemjr_gp", "hr_appraisal_oca.group_appraisal_hr_officer"),
        ("nuvemjr_marketing_agency.role_nuvemjr_comercial", "nuvemjr_marketing_agency.group_menu_subscriptions"),
        ("nuvemjr_marketing_agency.role_nuvemjr_comercial", "hr_appraisal_oca.group_appraisal_user"),
        ("nuvemjr_marketing_agency.role_nuvemjr_adm_fin", "nuvemjr_marketing_agency.group_menu_subscriptions"),
        ("nuvemjr_marketing_agency.role_nuvemjr_adm_fin", "hr_appraisal_oca.group_appraisal_user"),
        ("nuvemjr_marketing_agency.role_nuvemjr_marketing", "hr_appraisal_oca.group_appraisal_user"),
        ("nuvemjr_marketing_agency.role_nuvemjr_projetos", "hr_appraisal_oca.group_appraisal_user"),
        ("nuvemjr_marketing_agency.role_nuvemjr_trainee", "hr_appraisal_oca.group_appraisal_user"),
    ]
    for role_xmlid, grp_xmlid in sub_app_role_groups:
        role = env.ref(role_xmlid, raise_if_not_found=False)
        grp = env.ref(grp_xmlid, raise_if_not_found=False)
        if role and grp and grp not in role.implied_ids:
            role.sudo().write({"implied_ids": [(4, grp.id)]})

    restricted_role_cleanup = [
        "nuvemjr_marketing_agency.role_nuvemjr_conselheiro",
        "nuvemjr_marketing_agency.role_nuvemjr_contador",
        "nuvemjr_marketing_agency.role_nuvemjr_alumni",
    ]
    for role_xmlid in restricted_role_cleanup:
        role = env.ref(role_xmlid, raise_if_not_found=False)
        if not role:
            continue
        for grp_xmlid in (
            "nuvemjr_marketing_agency.group_menu_subscriptions",
            "hr_appraisal_oca.group_appraisal_user",
            "hr_appraisal_oca.group_appraisal_hr_officer",
        ):
            grp = env.ref(grp_xmlid, raise_if_not_found=False)
            if grp and grp in role.implied_ids:
                role.sudo().write({"implied_ids": [(3, grp.id)]})


def ensure_horizonte_department_metadata(env):
    """Define cores, slugs e escopo estratégico do Portal Horizonte nas diretorias da Nuvem Jr."""
    if "horizonte_color" not in env["hr.department"]._fields:
        return
    specs = [
        (
            "nuvemjr_marketing_agency.hr_dept_presidencia",
            "#2563eb",
            "t-presidencia",
            "fa-university",
            "Liderança institucional, conselho e novos parceiros seniores.",
        ),
        (
            "nuvemjr_marketing_agency.hr_dept_adm_fin",
            "#0891b2",
            "t-adm-fin",
            "fa-line-chart",
            "Gestão financeira, precificação, orçamento e frente de inovação.",
        ),
        (
            "nuvemjr_marketing_agency.hr_dept_comercial",
            "#059669",
            "t-comercial",
            "fa-handshake-o",
            "Vendas, parcerias com EJs, propostas de cultura e grupos de trabalho.",
        ),
        (
            "nuvemjr_marketing_agency.hr_dept_marketing",
            "#ea580c",
            "t-marketing",
            "fa-bullhorn",
            "Comunicação, campanhas de vendas, redes sociais, blog e site.",
        ),
        (
            "nuvemjr_marketing_agency.hr_dept_projetos",
            "#7c3aed",
            "t-projetos",
            "fa-rocket",
            "Consultoria, jornada do cliente, briefing e capacitações técnicas.",
        ),
        (
            "nuvemjr_marketing_agency.hr_dept_gestao_pessoas",
            "#d97706",
            "t-gp",
            "fa-users",
            "Jornada do membro, acompanhamento e desempenho, seleção e desligamento.",
        ),
    ]
    for xmlid, color, slug, icon, desc in specs:
        dept = env.ref(xmlid, raise_if_not_found=False)
        if dept:
            dept.sudo().write(
                {
                    "horizonte_color": color,
                    "horizonte_external_slug": slug,
                    "horizonte_icon": icon,
                    "horizonte_description": desc,
                }
            )


def migrate_existing_members_to_roles(env):
    """Migra membros ativos vinculados a funcionários para as roles gerenciadas pelo RH."""
    employees = env["hr.employee"].sudo().search(
        [("active", "=", True), ("user_id", "!=", False)]
    )
    if employees:
        employees.with_context(skip_nuvemjr_privilege_check=True).action_sync_nuvemjr_roles(
            replace_all=True
        )


def ensure_test_role_users(env):
    """Cria de forma idempotente 15 usuários/funcionários de teste cobrindo todos os cargos e áreas."""
    Users = env["res.users"].sudo().with_context(
        no_reset_password=True,
        skip_nuvemjr_role_sync=True,
        skip_nuvemjr_privilege_check=True,
    )
    Employees = env["hr.employee"].sudo().with_context(
        skip_nuvemjr_role_sync=True,
        skip_nuvemjr_privilege_check=True,
    )
    company = env.ref("base.main_company", raise_if_not_found=False) or env.company

    specs = [
        ("[Teste] Trainee", "teste.trainee@nuvemjr.com.br", "hr_job_trainee", None, True),
        ("[Teste] Assessor Comercial", "teste.assessor.comercial@nuvemjr.com.br", "hr_job_assessor", "hr_dept_comercial", True),
        ("[Teste] Gerente Comercial", "teste.gerente.comercial@nuvemjr.com.br", "hr_job_gerente", "hr_dept_comercial", True),
        ("[Teste] Assessor Marketing", "teste.assessor.marketing@nuvemjr.com.br", "hr_job_assessor", "hr_dept_marketing", True),
        ("[Teste] Gerente Marketing", "teste.gerente.marketing@nuvemjr.com.br", "hr_job_gerente", "hr_dept_marketing", True),
        ("[Teste] Assessor Projetos", "teste.assessor.projetos@nuvemjr.com.br", "hr_job_assessor", "hr_dept_projetos", True),
        ("[Teste] Gerente Projetos", "teste.gerente.projetos@nuvemjr.com.br", "hr_job_gerente", "hr_dept_projetos", True),
        ("[Teste] Assessor GP", "teste.assessor.gp@nuvemjr.com.br", "hr_job_assessor", "hr_dept_gestao_pessoas", True),
        ("[Teste] Gerente GP", "teste.gerente.gp@nuvemjr.com.br", "hr_job_gerente", "hr_dept_gestao_pessoas", True),
        ("[Teste] Assessor Adm-Fin", "teste.assessor.admfin@nuvemjr.com.br", "hr_job_assessor", "hr_dept_adm_fin", True),
        ("[Teste] Gerente Adm-Fin", "teste.gerente.admfin@nuvemjr.com.br", "hr_job_gerente", "hr_dept_adm_fin", True),
        ("[Teste] Diretor Nuvem", "teste.diretor@nuvemjr.com.br", "hr_job_diretor", "hr_dept_presidencia", True),
        ("[Teste] Presidente Nuvem", "teste.presidente@nuvemjr.com.br", "hr_job_presidente", "hr_dept_presidencia", True),
        ("[Teste] Conselheiro Nuvem", "teste.conselheiro@nuvemjr.com.br", "hr_job_conselheiro", "hr_dept_conselho", True),
        ("[Teste] Alumni Nuvem", "teste.alumni@nuvemjr.com.br", "hr_job_alumni", "hr_dept_alumni", False),
    ]

    for name, login, job_xmlid, dept_xmlid, emp_active in specs:
        job = env.ref(f"nuvemjr_marketing_agency.{job_xmlid}", raise_if_not_found=False)
        dept = (
            env.ref(f"nuvemjr_marketing_agency.{dept_xmlid}", raise_if_not_found=False)
            if dept_xmlid
            else False
        )
        user = Users.with_context(active_test=False).search([("login", "=", login)], limit=1)
        if not user:
            user = Users.create(
                {
                    "name": name,
                    "login": login,
                    "email": login,
                    "password": "nuvem123",
                    "company_id": company.id,
                    "company_ids": [(6, 0, [company.id])],
                }
            )

        emp = Employees.with_context(active_test=False).search(
            [("user_id", "=", user.id)], limit=1
        )
        if not emp:
            emp = Employees.create(
                {
                    "name": name,
                    "user_id": user.id,
                    "job_id": job.id if job else False,
                    "department_id": dept.id if dept else False,
                    "work_email": login,
                    "company_id": company.id,
                }
            )
        if emp_active:
            if not emp.active:
                emp.action_unarchive()
            emp.with_context(
                skip_nuvemjr_role_sync=False,
                skip_nuvemjr_privilege_check=True,
            ).action_sync_nuvemjr_roles(replace_all=True)
        else:
            if emp.active:
                emp.action_archive()
            user.action_apply_nuvemjr_alumni_role()

    # Usuário de teste dedicado para a role Contador (perfil contábil externo sem vínculo de diretoria)
    contador_role = env.ref("nuvemjr_marketing_agency.role_nuvemjr_contador", raise_if_not_found=False)
    if contador_role:
        contador_login = "teste.contador@nuvemjr.com.br"
        contador_user = Users.with_context(active_test=False).search(
            [("login", "=", contador_login)], limit=1
        )
        if not contador_user:
            contador_user = Users.create(
                {
                    "name": "[Teste] Contador Nuvem",
                    "login": contador_login,
                    "email": contador_login,
                    "password": "nuvem123",
                    "company_id": company.id,
                    "company_ids": [(6, 0, [company.id])],
                }
            )
        if contador_role not in contador_user.role_line_ids.mapped("role_id"):
            contador_user.write(
                {
                    "active": True,
                    "role_line_ids": [(5, 0, 0), (0, 0, {"role_id": contador_role.id})],
                }
            )
            contador_user.set_groups_from_roles(force=True)


_CITY_NAME_ALIASES = {
    "amparo de sao francisco": "amparo do sao francisco",
    "boa saude": "januario cicco",
    "dona eusebia": "dona euzebia",
    "fortaleza do tabocao": "tabocao",
    "muquem de sao francisco": "muquem do sao francisco",
    "santa teresinha": "santa terezinha",
    "santo antonio do leverger": "santo antonio de leverger",
    "sao thome das letras": "sao tome das letras",
}


def _normalize_city_name(name):
    """Normaliza nome de município para pareamento entre l10n_br e l10n_br_base."""
    if isinstance(name, dict):
        name = name.get("en_US") or name.get("pt_BR") or next(iter(name.values()), "")
    raw = unicodedata.normalize("NFKD", (name or "").strip().lower())
    ascii_s = "".join(ch for ch in raw if not unicodedata.combining(ch))
    for ch in ("'", "`", "-", ".", ","):
        ascii_s = ascii_s.replace(ch, " ")
    norm = " ".join(ascii_s.split())
    return _CITY_NAME_ALIASES.get(norm, norm)


def deduplicate_brazilian_cities(env):
    """Consolida municípios do l10n_br nativo nos registros IBGE do l10n_br_base."""
    City = env["res.city"].sudo()
    if "ibge_code" not in City._fields:
        return
    country_br = env.ref("base.br", raise_if_not_found=False)
    if not country_br:
        return

    cr = env.cr
    # Corrige tradução automática literal de "Sales" (SP) -> "Vendas" em pt_BR
    cr.execute(
        """
        UPDATE res_city
        SET name = jsonb_set(name, '{pt_BR}', '"Sales"'::jsonb)
        WHERE country_id = %s
          AND name->>'en_US' = 'Sales'
          AND name->>'pt_BR' = 'Vendas'
        """,
        [country_br.id],
    )
    cr.execute(
        """
        SELECT id, state_id, COALESCE(name->>'en_US', name->>'pt_BR', ''), ibge_code
        FROM res_city
        WHERE country_id = %s
        """,
        [country_br.id],
    )
    rows = cr.fetchall()
    old_rows = [(cid, sid, cname) for cid, sid, cname, ibge in rows if not ibge]
    if not old_rows:
        _logger.info("deduplicate_brazilian_cities: nenhum município duplicado sem IBGE.")
        return

    new_by_key = {}
    for cid, sid, cname, ibge in rows:
        if ibge:
            new_by_key[(sid, _normalize_city_name(cname))] = cid

    matched = []
    unmatched = []
    for old_id, sid, cname in old_rows:
        new_id = new_by_key.get((sid, _normalize_city_name(cname)))
        if new_id and new_id != old_id:
            matched.append((old_id, new_id))
        else:
            unmatched.append((old_id, sid, cname))

    _logger.info(
        "deduplicate_brazilian_cities: %s pareados, %s sem correspondência (de %s).",
        len(matched),
        len(unmatched),
        len(old_rows),
    )
    max_unmatched = max(55, int(len(old_rows) * 0.01))
    if len(unmatched) > max_unmatched:
        raise RuntimeError(
            f"deduplicate_brazilian_cities: {len(unmatched)} municípios sem correspondência "
            f"(limite {max_unmatched}): {unmatched[:10]}"
        )

    if not matched:
        return

    old_ids = [o for o, _ in matched]
    values_sql = ", ".join(f"({o}, {n})" for o, n in matched)

    cr.execute(
        """
        SELECT c.conrelid::regclass::text AS tbl, a.attname AS col
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
        WHERE c.contype = 'f' AND c.confrelid = 'res_city'::regclass
        """
    )
    for tbl, col in cr.fetchall():
        cr.execute(
            f"""
            UPDATE {tbl} AS t
            SET {col} = m.new_id
            FROM (VALUES {values_sql}) AS m(old_id, new_id)
            WHERE t.{col} = m.old_id
            """
        )

    cr.execute(
        f"""
        UPDATE ir_model_data AS d
        SET res_id = m.new_id
        FROM (VALUES {values_sql}) AS m(old_id, new_id)
        WHERE d.model = 'res.city' AND d.res_id = m.old_id
        """
    )
    cr.execute("DELETE FROM res_city WHERE id = ANY(%s)", [old_ids])
    env.invalidate_all()


def apply_nuvemjr_brazilian_localization(env):
    """Configura endereço estruturado BR, provedor gratuito ViaCEP e parceiro demo."""
    _apply_company_branding(env)

    icp = env["ir.config_parameter"].sudo()
    if not icp.get_str("l10n_zip.cep_ws_provider"):
        icp.set_str("l10n_zip.cep_ws_provider", "viacep")

    demo_partner = env.ref(
        "nuvemjr_marketing_agency.demo_partner_cafe_serra", raise_if_not_found=False
    )
    if demo_partner:
        state_rs = env.ref("base.state_br_rs", raise_if_not_found=False)
        caxias = env.ref("l10n_br_base.city_4305108", raise_if_not_found=False)
        demo_vals = {}
        if state_rs and not demo_partner.state_id:
            demo_vals["state_id"] = state_rs.id
        if caxias and "city_id" in demo_partner._fields and not demo_partner.city_id:
            demo_vals["city_id"] = caxias.id
        if demo_vals:
            demo_partner.sudo().write(demo_vals)


def _set_default_sidebar_invisible(env):
    """Oculta a barra lateral do muk_web_appsbar por padrão para todos os usuários."""
    Users = env["res.users"].with_context(active_test=False).sudo()
    if "sidebar_type" not in Users._fields:
        return
    users = Users.search([("sidebar_type", "!=", "invisible")])
    if users:
        users.write({"sidebar_type": "invisible"})


def ensure_subscription_and_appraisal_setup(env):
    """Configura produtos assináveis, modelo padrão de avaliação e traduções pt_BR."""
    langs = [
        code
        for code in env["res.lang"].sudo().search([]).mapped("code")
        if code.startswith("pt")
    ]
    if "pt_BR" not in langs and env["res.lang"].sudo().search([("code", "=", "pt_BR")], limit=1):
        langs.append("pt_BR")

    # 1. Produtos de Retainer assináveis
    sub_tmpl = env.ref(
        "nuvemjr_marketing_agency.sub_tmpl_retainer_mensal",
        raise_if_not_found=False,
    )
    if sub_tmpl:
        for prod_xmlid in (
            "nuvemjr_marketing_agency.product_prod_redes_sociais",
            "nuvemjr_marketing_agency.product_prod_trafego_pago",
        ):
            prod = env.ref(prod_xmlid, raise_if_not_found=False)
            if prod and "subscribable" in prod.product_tmpl_id._fields:
                tmpl_vals = {}
                if not prod.product_tmpl_id.subscribable:
                    tmpl_vals["subscribable"] = True
                if not prod.product_tmpl_id.subscription_template_id:
                    tmpl_vals["subscription_template_id"] = sub_tmpl.id
                if tmpl_vals:
                    prod.product_tmpl_id.sudo().write(tmpl_vals)

    # 2. Estágios de assinatura em pt_BR (preserva en_US para testes OCA)
    stage_translations = [
        (
            "subscription_oca.subscription_stage_draft",
            "Rascunho",
            "Rascunho, ainda em definição comercial ou de escopo.",
        ),
        (
            "subscription_oca.subscription_stage_ready",
            "Pronta para iniciar",
            "Assinatura pronta para iniciar, aguardando a data de início ou ativação manual.",
        ),
        (
            "subscription_oca.subscription_stage_in_progress",
            "Em andamento",
            "Assinatura ativa em faturamento recorrente automático conforme o modelo configurado.",
        ),
        (
            "subscription_oca.subscription_stage_closed",
            "Encerrada",
            "Estágio final de uma assinatura encerrada.",
        ),
    ]
    for xmlid, pt_name, pt_desc in stage_translations:
        stage = env.ref(xmlid, raise_if_not_found=False)
        if stage:
            for lang_code in langs or ["pt_BR"]:
                stage.sudo().with_context(lang=lang_code).write(
                    {"name": pt_name, "description": pt_desc}
                )

    # 3. Motivos de encerramento padrão em português (somente se ainda estiverem em inglês)
    reason_translations = [
        (
            "subscription_oca.close_reason_expensive",
            "The subscription is too expensive",
            "A assinatura está muito cara",
        ),
        (
            "subscription_oca.close_reason_requirement",
            "Subscription does not meet my requirements",
            "A assinatura não atende mais às necessidades",
        ),
        (
            "subscription_oca.close_reason_ended",
            "The subscription ended",
            "Prazo contratual encerrado",
        ),
        (
            "subscription_oca.close_reason_use",
            "I don't really use it",
            "Baixa utilização do serviço",
        ),
        (
            "subscription_oca.close_reason_other",
            "Other",
            "Outro",
        ),
    ]
    for xmlid, old_en, pt_name in reason_translations:
        reason = env.ref(xmlid, raise_if_not_found=False)
        if reason and reason.name == old_en:
            reason.sudo().write({"name": pt_name})

    # 4. Template padrão de avaliação de desempenho
    default_appraisal_tmpl = env.ref(
        "nuvemjr_marketing_agency.appraisal_tmpl_semestral",
        raise_if_not_found=False,
    )
    if default_appraisal_tmpl:
        icp = env["ir.config_parameter"].sudo()
        if not icp.get_int("hr_appraisal_oca.default_appraisal_template_id", 0):
            icp.set_str(
                "hr_appraisal_oca.default_appraisal_template_id",
                str(default_appraisal_tmpl.id),
            )

    # 5. Tipo de atividade e e-mails de avaliação em pt_BR (com identidade visual Nuvem Jr.)
    act_type = env.ref("hr_appraisal_oca.mail_act_hr_appraisal_cfr", raise_if_not_found=False)
    if act_type:
        for lang_code in langs or ["pt_BR"]:
            act_type.sudo().with_context(lang=lang_code).write(
                {"name": "Avaliação de Desempenho", "summary": "Avaliações"}
            )

    mail_translations = [
        (
            "hr_appraisal_oca.mail_template_appraisal_request",
            {
                "name": "RH: Solicitação de Avaliação pela Liderança",
                "subject": "Avaliação Solicitada",
                "description": "Enviado manualmente ao membro pelo avaliador ao solicitar uma avaliação",
                "body_html": (
                    '<div style="margin: 0px; padding: 0px;">'
                    '<p style="margin: 0px; padding: 0px; font-size: 13px;">'
                    'Olá, <t t-if="object.employee_id.work_email"><t t-out="object.employee_id.name or \'\'"/>,</t> '
                    '<t t-foreach="object.manager_ids" t-as="manager">'
                    '<t t-if="user.id not in object.manager_user_ids.ids"><t t-out="manager.name or \'\'"/>, </t>'
                    "</t><br/>"
                    'Uma avaliação de desempenho foi solicitada por <t t-out="user.name or \'\'"/>.<br/><br/>'
                    '<t t-if="ctx.get(\'user_body\')">'
                    '<div style="margin: 16px 0px; padding: 8px 16px; background-color: #F1F1F1;">'
                    '<t t-out="ctx.get(\'user_body\')"/></div></t>'
                    '<t t-if="ctx.get(\'recipient_users\')">'
                    '<p style="margin: 16px 0px; padding: 8px 16px; text-align: center;">'
                    '<t t-set="link" t-value="\'/mail/view?model=hr.appraisal&amp;res_id=%s\' % object.id"/>'
                    '<a style="background-color:#3080F9; padding: 8px 16px; text-decoration: none; color: #fff; border-radius: 5px;" '
                    't-att-href="link">Ver Avaliação</a></p></t></p></div>'
                ),
            },
        ),
        (
            "hr_appraisal_oca.mail_template_appraisal_request_from_employee",
            {
                "name": "RH: Solicitação de Avaliação pelo Membro",
                "subject": "{{ user.name or ''}} solicitou uma Avaliação",
                "description": "Enviado manualmente ao avaliador pelo membro que solicita uma avaliação",
                "body_html": (
                    '<div style="margin: 0px; padding: 0px;">'
                    '<p style="margin: 0px; padding: 0px; font-size: 13px;">'
                    'Olá, <t t-foreach="object.manager_ids" t-as="manager">'
                    '<t t-if="manager.work_email"><t t-out="manager.name or \'\'"/>, </t></t><br/>'
                    '<t t-out="user.name or \'\'"/> solicitou uma avaliação de desempenho.<br/><br/>'
                    '<t t-if="ctx.get(\'user_body\')">'
                    '<div style="margin: 16px 0px; padding: 8px 16px; background-color: #F1F1F1;">'
                    '<t t-out="ctx.get(\'user_body\')"/></div></t>'
                    '<t t-if="ctx.get(\'recipient_users\')">'
                    '<p style="margin: 16px 0px; padding: 8px 16px; text-align: center;">'
                    '<t t-set="link" t-value="\'/mail/view?model=hr.appraisal&amp;res_id=%s\' % object.id"/>'
                    '<a style="background-color:#3080F9; padding: 8px 16px; text-decoration: none; color: #fff; border-radius: 5px;" '
                    't-att-href="link">Ver Avaliação</a></p></t></p></div>'
                ),
            },
        ),
        (
            "hr_appraisal_oca.mail_template_appraisal_confirmation",
            {
                "name": "RH: Confirmação de Avaliação",
                "subject": "{{object.employee_id.name}}: Avaliação Confirmada",
                "description": "Enviado automaticamente ao membro e ao avaliador quando a avaliação é confirmada",
                "body_html": (
                    '<div style="margin: 0px; padding: 0px;">'
                    '<p style="margin: 0px; padding: 0px; font-size: 13px;">'
                    'A avaliação de desempenho de <t t-out="object.employee_id.name or \'membro\'"/> foi confirmada.<br/><br/>'
                    "Agendem juntos a data da conversa de avaliação e preencham os feedbacks.<br/><br/>"
                    '<t t-if="ctx.get(\'recipient_users\')">'
                    '<p style="margin: 16px 0px; text-align: center;">'
                    '<t t-set="link" t-value="\'/mail/view?model=hr.appraisal&amp;res_id=%s\' % object.id"/>'
                    '<a style="background-color:#3080F9; padding: 8px 16px; text-decoration: none; color: #fff; border-radius: 5px;" '
                    't-att-href="link">Ver Avaliação</a></p></t></p></div>'
                ),
            },
        ),
        (
            "hr_appraisal_oca.mail_template_appraisal_completed",
            {
                "name": "RH: Avaliação Concluída",
                "subject": "Sua Avaliação foi concluída",
                "description": "Enviado automaticamente ao membro e ao avaliador quando a avaliação é concluída",
                "body_html": (
                    '<div>A avaliação foi marcada como <strong style="font-weight:bold;">Concluída</strong> '
                    'por <t t-out="user.name or \'\'"/>.<br/><br/>'
                    '<t t-if="ctx.get(\'recipient_users\')">'
                    '<p style="margin-top:24px;margin-bottom:16px">'
                    '<t t-set="link" t-value="\'/mail/view?model=hr.appraisal&amp;res_id=%s\' % object.id"/>'
                    '<a style="text-decoration:none;background-color:#3080F9;padding:10px;color:#fff;border-radius:5px;" '
                    't-att-href="link">Ver Avaliação</a></p></t></div>'
                ),
            },
        ),
    ]
    for xmlid, vals in mail_translations:
        tmpl = env.ref(xmlid, raise_if_not_found=False)
        if tmpl:
            for lang_code in langs or ["pt_BR"]:
                tmpl.sudo().with_context(lang=lang_code).write(vals)


def _clean_migrated_sub_line_name(raw_name):
    """Normaliza descrição de linha de fatura futura removendo sufixos de mês específico."""
    import re

    text = (raw_name or "").strip()
    lower = text.lower()
    if "trafego pago" in lower or "tráfego pago" in lower:
        return "Repasse Colab — Tráfego Pago Facto"
    if "social media" in lower and "nuvem" in lower:
        return "Gestão de Social Media da Nuvem"
    if lower.startswith("social media"):
        return "Gestão de Redes Sociais (Mensal)"
    first_line = text.splitlines()[0].strip() if text else ""
    first_line = re.sub(
        r"\s*[-–]\s*(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)(\s*/?\s*\d{2,4})?$",
        "",
        first_line,
        flags=re.IGNORECASE,
    ).strip()
    return first_line or "Serviço Recorrente"


def migrate_future_draft_invoices_to_subscriptions(env):
    """Migra faturas futuras em rascunho de clientes ativos para Assinaturas (subscription_oca)."""
    if "sale.subscription" not in env:
        return
    Move = env["account.move"].sudo()
    Subscription = env["sale.subscription"].sudo()
    SubLine = env["sale.subscription.line"].sudo()

    company = env.ref("base.main_company", raise_if_not_found=False) or env.company
    tmpl_retainer = env.ref(
        "nuvemjr_marketing_agency.sub_tmpl_retainer_mensal", raise_if_not_found=False
    )
    prod_social = env.ref(
        "nuvemjr_marketing_agency.product_prod_redes_sociais", raise_if_not_found=False
    )
    prod_ads = env.ref(
        "nuvemjr_marketing_agency.product_prod_trafego_pago", raise_if_not_found=False
    )
    tag_retainer = env.ref(
        "nuvemjr_marketing_agency.subscription_tag_retainer", raise_if_not_found=False
    )
    tag_social = env.ref(
        "nuvemjr_marketing_agency.subscription_tag_social", raise_if_not_found=False
    )
    tag_ads = env.ref(
        "nuvemjr_marketing_agency.subscription_tag_ads", raise_if_not_found=False
    )
    if not tmpl_retainer or not prod_social:
        return

    draft_moves = Move.search(
        [
            ("move_type", "=", "out_invoice"),
            ("state", "=", "draft"),
            ("subscription_id", "=", False),
            ("partner_id", "!=", company.partner_id.id),
            ("invoice_date", ">=", date(2026, 12, 1)),
        ],
        order="partner_id, invoice_date asc, id asc",
    )
    if not draft_moves:
        return

    by_partner = {}
    for move in draft_moves:
        by_partner.setdefault(move.partner_id, Move)
        by_partner[move.partner_id] |= move

    default_pricelist = env["product.pricelist"].sudo().search(
        [("currency_id", "=", company.currency_id.id)], limit=1
    ) or env["product.pricelist"].sudo().search([], limit=1)

    for partner, moves in by_partner.items():
        first_date = moves[0].invoice_date
        last_date = moves[-1].invoice_date
        next_date = last_date + relativedelta(months=1)
        latest_move = moves[-1]
        mig_code = f"RET-MIG-{partner.id}"

        sub = Subscription.search(
            [("partner_id", "=", partner.id), ("code", "=", mig_code)], limit=1
        )
        if not sub:
            pricelist = (
                partner.with_company(company).property_product_pricelist
                or default_pricelist
            )
            tag_ids = []
            if tag_retainer:
                tag_ids.append(tag_retainer.id)

            product_lines = latest_move.invoice_line_ids.filtered(
                lambda l: l.display_type == "product"
            )
            line_specs = []
            for inv_line in product_lines:
                raw_name = inv_line.name or ""
                lower_name = raw_name.lower()
                prod = inv_line.product_id
                if not prod:
                    if ("trafego" in lower_name or "tráfego" in lower_name or "ads" in lower_name) and prod_ads:
                        prod = prod_ads
                    else:
                        prod = prod_social
                if ("social" in lower_name or prod == prod_social) and tag_social and tag_social.id not in tag_ids:
                    tag_ids.append(tag_social.id)
                if ("trafego" in lower_name or "tráfego" in lower_name or "ads" in lower_name or prod == prod_ads) and tag_ads and tag_ads.id not in tag_ids:
                    tag_ids.append(tag_ads.id)
                line_specs.append(
                    {
                        "product_id": prod.id,
                        "name": _clean_migrated_sub_line_name(raw_name),
                        "product_uom_qty": inv_line.quantity or 1.0,
                        "price_unit": inv_line.price_unit,
                        "discount": inv_line.discount,
                        "tax_ids": [(6, 0, inv_line.tax_ids.ids)],
                        "analytic_distribution": inv_line.analytic_distribution or False,
                    }
                )

            sub = Subscription.create(
                {
                    "partner_id": partner.id,
                    "company_id": company.id,
                    "template_id": tmpl_retainer.id,
                    "code": mig_code,
                    "pricelist_id": pricelist.id,
                    "fiscal_position_id": latest_move.fiscal_position_id.id or False,
                    "journal_id": latest_move.journal_id.id or False,
                    "user_id": latest_move.invoice_user_id.id or env.uid,
                    "tag_ids": [(6, 0, tag_ids)],
                    "description": (
                        f"Assinatura migrada das faturas futuras em rascunho "
                        f"({first_date.strftime('%m/%Y')} a {last_date.strftime('%m/%Y')})."
                    ),
                }
            )
            for spec in line_specs:
                sub_line = SubLine.create(
                    {
                        "sale_subscription_id": sub.id,
                        "product_id": spec["product_id"],
                        "product_uom_qty": spec["product_uom_qty"],
                        "analytic_distribution": spec["analytic_distribution"],
                    }
                )
                sub_line.write(
                    {
                        "name": spec["name"],
                        "price_unit": spec["price_unit"],
                        "discount": spec["discount"],
                        "tax_ids": spec["tax_ids"],
                    }
                )

            sub.action_start_subscription()
            sub.write(
                {
                    "date_start": first_date,
                    "recurring_next_date": next_date,
                }
            )

        moves.write({"subscription_id": sub.id, "invoice_origin": sub.name})


def post_init_hook(env):
    _configure_crm_stages(env)
    _link_service_income_account(env)
    _setup_date_ranges_and_dre_instance(env)
    _setup_project_groups(env)
    _setup_demo_timesheet(env)
    ensure_offboarding_master_data(env)
    ensure_nuvemjr_roles_and_mappings(env)
    ensure_horizonte_department_metadata(env)
    ensure_subscription_and_appraisal_setup(env)
    deduplicate_brazilian_cities(env)
    apply_nuvemjr_brazilian_localization(env)
    apply_nuvemjr_website_setup(env)
    _configure_app_menu_order(env)
    _grant_conselheiro_submenus(env)
    _repair_app_menu_icons(env)
    migrate_existing_members_to_roles(env)
    ensure_test_role_users(env)
    _set_default_sidebar_invisible(env)

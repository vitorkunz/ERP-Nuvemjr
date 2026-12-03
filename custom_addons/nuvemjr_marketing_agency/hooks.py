import base64
from datetime import date
from dateutil.relativedelta import relativedelta

from odoo.tools.misc import file_open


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
        "street": "Av. Roraima, 1000 — Camobi",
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


def post_init_hook(env):
    _configure_crm_stages(env)
    _link_service_income_account(env)
    _setup_date_ranges_and_dre_instance(env)
    _setup_project_groups(env)
    _setup_demo_timesheet(env)
    apply_nuvemjr_branding_and_icons(env)
    apply_nuvemjr_website_setup(env)

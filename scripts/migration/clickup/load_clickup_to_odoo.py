"""Idempotent XML-RPC loader from ClickUp staging JSONs into Odoo 20.0."""

import argparse
import csv
from html import escape
import json
import os
import re
import sys
import xmlrpc.client

DEFAULT_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staging")
EXT_MODULE = "nuvemjr_clickup"
IMPORT_CONTEXT = {
    "mail_create_nosubscribe": True,
    "mail_create_nolog": True,
    "tracking_disable": True,
    "mail_auto_subscribe_no_notify": True,
    "no_reset_password": True,
}

DEPARTMENT_MAP = {
    "presidencia": "Presidência",
    "presidência": "Presidência",
    "comercial": "Comercial",
    "marketing": "Marketing",
    "projetos": "Projetos",
    "gp": "Gestão de Pessoas",
    "gestão de pessoas": "Gestão de Pessoas",
    "adm-fin": "Administrativo-Financeiro",
    "administrativo-financeiro": "Administrativo-Financeiro",
}

JOB_MAP = {
    "presidente": "Presidente",
    "diretor": "Diretor",
    "gerente": "Gerente",
    "membro": "Assessor",
    "assessor": "Assessor",
    "trainee": "Trainee",
}

INSTITUTIONAL_ROLES = {"institucional", "diretoria"}
DEFAULT_INCLUDED_INSTITUTIONAL_EMAILS = {
    "contato@nuvemjr.com.br",
    "adm.fin@nuvemjr.com.br",
}


class OdooRpc:
    """Thin XML-RPC wrapper for Odoo 20."""

    def __init__(self, url, db, user, password):
        self.url = url.rstrip("/")
        self.db = db
        self.user = user
        self.password = password
        common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", allow_none=True)
        self.uid = common.authenticate(self.db, self.user, self.password, {})
        if not self.uid:
            raise RuntimeError(f"Falha na autenticacao XML-RPC em {self.url} (db={self.db}, user={self.user}).")
        self.models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", allow_none=True)
        self.xmlid_cache = {}
        for rec in self.search_read(
            "ir.model.data",
            [("module", "=", EXT_MODULE)],
            ["name", "model", "res_id"],
        ):
            self.xmlid_cache[rec["name"]] = (rec["model"], rec["res_id"])

    def execute(self, model, method, *args, **kwargs):
        return self.models.execute_kw(
            self.db, self.uid, self.password, model, method, list(args), kwargs
        )

    def search_read(self, model, domain, fields=None):
        kwargs = {"fields": fields} if fields else {}
        return self.execute(model, "search_read", domain, **kwargs)

    def find_by_xmlid(self, name):
        return self.xmlid_cache.get(name, (None, None))

    def upsert_by_xmlid(self, xmlid_name, model, vals, context=None):
        existing_model, res_id = self.find_by_xmlid(xmlid_name)
        merged_ctx = dict(IMPORT_CONTEXT)
        if context:
            merged_ctx.update(context)
        kwargs = {"context": merged_ctx}
        if res_id and existing_model == model:
            existing = self.execute(model, "search", [("id", "=", res_id)])
            if existing:
                self.execute(model, "write", [res_id], vals, **kwargs)
                return res_id, False
            # Clean stale ir.model.data if record was deleted manually
            stale = self.execute(
                "ir.model.data",
                "search",
                [("module", "=", EXT_MODULE), ("name", "=", xmlid_name)],
            )
            if stale:
                self.execute("ir.model.data", "unlink", stale)
            self.xmlid_cache.pop(xmlid_name, None)

        new_id = self.execute(model, "create", vals, **kwargs)
        self.execute(
            "ir.model.data",
            "create",
            {
                "module": EXT_MODULE,
                "name": xmlid_name,
                "model": model,
                "res_id": new_id,
                "noupdate": True,
            },
        )
        self.xmlid_cache[xmlid_name] = (model, new_id)
        return new_id, True


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _format_html_notes(description, extra_lines, clickup_url):
    parts = []
    if description:
        parts.append(f"<p>{escape(description).replace(chr(10), '<br/>')}</p>")
    if extra_lines:
        items = "".join(f"<li><b>{escape(k)}:</b> {escape(str(v))}</li>" for k, v in extra_lines)
        parts.append(f"<ul>{items}</ul>")
    if clickup_url:
        safe_url = escape(clickup_url)
        parts.append(f'<p>Origem ClickUp: <a href="{safe_url}" target="_blank">{safe_url}</a></p>')
    return "".join(parts)


def _resolve_user_id(assignees, user_map, odoo_users_by_login):
    for a in assignees or []:
        for candidate in (a.get("email"), a.get("username")):
            if not candidate:
                continue
            mapped = (user_map.get(candidate) or candidate).strip().lower()
            if mapped in odoo_users_by_login:
                return odoo_users_by_login[mapped]
    return False


def _ensure_tags(rpc, model, names, cache, apply_changes):
    tag_ids = []
    for raw_name in names or []:
        name = raw_name.strip()
        if not name:
            continue
        key = name.lower()
        if key not in cache:
            if not apply_changes:
                continue
            new_id = rpc.execute(model, "create", {"name": name})
            cache[key] = new_id
        tag_ids.append(cache[key])
    return tag_ids


def _find_or_create_partner(rpc, name, email, phone, apply_changes):
    if not name and not email:
        return False, False
    domain = []
    if email:
        domain = [("email", "=ilike", email)]
    elif name:
        domain = [("name", "=ilike", name)]
    found = rpc.search_read("res.partner", domain, ["id"])
    if found:
        return found[0]["id"], False
    if not apply_changes:
        return None, True
    vals = {
        "name": name or email,
        "company_type": "company" if name and not email else "person",
    }
    if email:
        vals["email"] = email
    if phone:
        vals["phone"] = str(phone)
    return rpc.execute("res.partner", "create", vals), True


def _slugify(value):
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def parse_members_csv(csv_path, include_institutional_emails=None):
    """Parse Google Workspace user CSV into active members/service users and skipped institutional accounts."""
    allowed_institutional = {
        e.strip().lower()
        for e in (
            include_institutional_emails
            if include_institutional_emails is not None
            else DEFAULT_INCLUDED_INSTITUTIONAL_EMAILS
        )
        if e.strip()
    }
    members = []
    skipped_institutional = []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for raw_row in reader:
            row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
            email = row.get("Email Address", "").lower()
            if not email:
                continue
            status = row.get("Status [READ ONLY]", "Active").lower()
            if status != "active":
                continue

            first_name = row.get("First Name", "")
            last_name = row.get("Last Name", "")
            full_name = f"{first_name} {last_name}".strip()
            raw_dir = row.get("Diretoria", "")
            raw_cargo = row.get("Cargo", "")
            dept_name = DEPARTMENT_MAP.get(raw_dir.lower())

            if raw_cargo.lower() in INSTITUTIONAL_ROLES:
                if email in allowed_institutional:
                    members.append(
                        {
                            "name": full_name,
                            "email": email,
                            "slug": _slugify(email),
                            "department_name": dept_name,
                            "job_name": None,
                            "create_employee": False,
                            "is_admin": False,
                        }
                    )
                else:
                    skipped_institutional.append(
                        {"name": full_name, "email": email, "cargo": raw_cargo, "diretoria": raw_dir}
                    )
                continue

            job_name = JOB_MAP.get(raw_cargo.lower())
            if not dept_name:
                raise ValueError(f"Diretoria nao mapeada para {email}: '{raw_dir}'")
            if not job_name:
                raise ValueError(f"Cargo nao mapeado para {email}: '{raw_cargo}'")

            if job_name == "Diretor" and dept_name == "Presidência":
                job_name = "Presidente"

            members.append(
                {
                    "name": full_name,
                    "email": email,
                    "slug": _slugify(email),
                    "department_name": dept_name,
                    "job_name": job_name,
                    "create_employee": True,
                    "is_admin": job_name in ("Diretor", "Presidente"),
                }
            )
    return members, skipped_institutional


def _load_group_ids(rpc):
    group_refs = [
        ("base", "group_user"),
        ("base", "group_system"),
        ("base", "group_erp_manager"),
        ("project", "group_project_user"),
        ("project", "group_project_manager"),
        ("sales_team", "group_sale_salesman_all_leads"),
        ("sales_team", "group_sale_manager"),
        ("hr_timesheet", "group_hr_timesheet_user"),
        ("hr_timesheet", "group_hr_timesheet_approver"),
        ("hr_timesheet", "group_timesheet_manager"),
        ("hr", "group_hr_user"),
        ("hr", "group_hr_manager"),
        ("account", "group_account_readonly"),
        ("account", "group_account_invoice"),
        ("account", "group_account_basic"),
        ("account", "group_account_user"),
        ("account", "group_account_manager"),
        ("hr_recruitment", "group_hr_recruitment_interviewer"),
        ("hr_recruitment", "group_hr_recruitment_user"),
        ("hr_recruitment", "group_hr_recruitment_manager"),
        ("website", "group_website_restricted_editor"),
        ("website", "group_website_designer"),
        ("event", "group_event_registration_desk"),
        ("event", "group_event_user"),
        ("event", "group_event_manager"),
        ("mass_mailing", "group_mass_mailing_user"),
        ("mass_mailing", "group_mass_mailing_campaign"),
        ("survey", "group_survey_user"),
        ("survey", "group_survey_manager"),
        ("hr_holidays", "group_hr_holidays_employee"),
        ("hr_holidays", "group_hr_holidays_responsible"),
        ("hr_holidays", "group_hr_holidays_user"),
        ("hr_holidays", "group_hr_holidays_manager"),
        ("hr_expense", "group_hr_expense_user"),
        ("hr_expense", "group_hr_expense_team_approver"),
        ("hr_expense", "group_hr_expense_manager"),
        ("nuvemjr_marketing_agency", "group_menu_sales"),
    ]
    modules = sorted({mod for mod, _ in group_refs})
    names = sorted({name for _, name in group_refs})
    rows = rpc.search_read(
        "ir.model.data",
        [("model", "=", "res.groups"), ("module", "in", modules), ("name", "in", names)],
        ["module", "name", "res_id"],
    )
    return {f"{r['module']}.{r['name']}": r["res_id"] for r in rows}


def _ensure_sales_menu_group(rpc, grp, apply_changes):
    key = "nuvemjr_marketing_agency.group_menu_sales"
    if key in grp or not apply_changes:
        return
    new_gid = rpc.execute(
        "res.groups",
        "create",
        {"name": "Acesso ao App Vendas (Nuvem Jr.)"},
        context=IMPORT_CONTEXT,
    )
    rpc.execute(
        "ir.model.data",
        "create",
        {
            "module": "nuvemjr_marketing_agency",
            "name": "group_menu_sales",
            "model": "res.groups",
            "res_id": new_gid,
            "noupdate": False,
        },
    )
    grp[key] = new_gid


def _sync_menu_visibility(rpc, grp, apply_changes):
    if not apply_changes:
        return
    menu_refs = [
        ("sale", "sale_menu_root"),
        ("hr_holidays", "menu_hr_holidays_root"),
        ("hr_expense", "menu_hr_expense_root"),
        ("hr_timesheet", "timesheet_menu_root"),
        ("utm", "menu_link_tracker_root"),
    ]
    rows = rpc.search_read(
        "ir.model.data",
        [
            ("model", "=", "ir.ui.menu"),
            ("module", "in", [m for m, _ in menu_refs]),
            ("name", "in", [n for _, n in menu_refs]),
        ],
        ["module", "name", "res_id"],
    )
    menus = {f"{r['module']}.{r['name']}": r["res_id"] for r in rows}

    if "sale.sale_menu_root" in menus and "nuvemjr_marketing_agency.group_menu_sales" in grp:
        rpc.execute(
            "ir.ui.menu",
            "write",
            [menus["sale.sale_menu_root"]],
            {"group_ids": [(6, 0, [grp["base.group_system"], grp["nuvemjr_marketing_agency.group_menu_sales"]])]},
            context=IMPORT_CONTEXT,
        )
    if "hr_holidays.menu_hr_holidays_root" in menus and "hr_holidays.group_hr_holidays_user" in grp:
        rpc.execute(
            "ir.ui.menu",
            "write",
            [menus["hr_holidays.menu_hr_holidays_root"]],
            {"group_ids": [(6, 0, [grp["base.group_system"], grp["hr_holidays.group_hr_holidays_user"]])]},
            context=IMPORT_CONTEXT,
        )
    if "hr_expense.menu_hr_expense_root" in menus and "hr_expense.group_hr_expense_user" in grp:
        rpc.execute(
            "ir.ui.menu",
            "write",
            [menus["hr_expense.menu_hr_expense_root"]],
            {"group_ids": [(6, 0, [grp["base.group_system"], grp["hr_expense.group_hr_expense_user"]])]},
            context=IMPORT_CONTEXT,
        )
    if "hr_timesheet.timesheet_menu_root" in menus and "hr.group_hr_user" in grp:
        rpc.execute(
            "ir.ui.menu",
            "write",
            [menus["hr_timesheet.timesheet_menu_root"]],
            {"group_ids": [(6, 0, [grp["base.group_system"], grp["hr.group_hr_user"]])]},
            context=IMPORT_CONTEXT,
        )
    if "utm.menu_link_tracker_root" in menus and "mass_mailing.group_mass_mailing_user" in grp:
        rpc.execute(
            "ir.ui.menu",
            "write",
            [menus["utm.menu_link_tracker_root"]],
            {"group_ids": [(6, 0, [grp["base.group_system"], grp["mass_mailing.group_mass_mailing_user"]])]},
            context=IMPORT_CONTEXT,
        )


def _build_member_group_commands(member, grp):
    add_keys = [
        "base.group_user",
        "project.group_project_user",
        "sales_team.group_sale_salesman_all_leads",
    ]
    remove_keys = []

    if member["is_admin"]:
        add_keys.extend(
            [
                "base.group_system",
                "nuvemjr_marketing_agency.group_menu_sales",
                "project.group_project_manager",
                "sales_team.group_sale_manager",
                "hr_timesheet.group_timesheet_manager",
                "hr.group_hr_manager",
                "account.group_account_manager",
                "hr_recruitment.group_hr_recruitment_manager",
                "website.group_website_designer",
                "event.group_event_manager",
                "mass_mailing.group_mass_mailing_user",
                "mass_mailing.group_mass_mailing_campaign",
                "survey.group_survey_manager",
                "hr_holidays.group_hr_holidays_manager",
                "hr_expense.group_hr_expense_manager",
            ]
        )
    else:
        dept = member.get("department_name") or ""
        email = member.get("email") or ""

        remove_keys.extend(
            [
                "base.group_system",
                "base.group_erp_manager",
                "sales_team.group_sale_manager",
                "hr_timesheet.group_timesheet_manager",
                "hr.group_hr_manager",
                "hr_recruitment.group_hr_recruitment_manager",
                "event.group_event_manager",
                "survey.group_survey_manager",
                "hr_holidays.group_hr_holidays_manager",
                "hr_expense.group_hr_expense_manager",
            ]
        )

        # Invoicing / Accounting
        if dept == "Administrativo-Financeiro" or email == "adm.fin@nuvemjr.com.br":
            add_keys.extend(["account.group_account_user", "account.group_account_basic"])
            remove_keys.extend(["account.group_account_readonly", "account.group_account_manager"])
        else:
            add_keys.append("account.group_account_readonly")
            remove_keys.extend(
                [
                    "account.group_account_invoice",
                    "account.group_account_basic",
                    "account.group_account_user",
                    "account.group_account_manager",
                ]
            )

        if dept == "Gestão de Pessoas":
            add_keys.extend(
                [
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_user",
                    "website.group_website_restricted_editor",
                    "event.group_event_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr_holidays.group_hr_holidays_user",
                    "hr_expense.group_hr_expense_user",
                ]
            )
            remove_keys.extend(
                [
                    "website.group_website_designer",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "survey.group_survey_user",
                    "nuvemjr_marketing_agency.group_menu_sales",
                    "project.group_project_manager",
                ]
            )
        elif dept == "Marketing":
            add_keys.extend(
                [
                    "website.group_website_designer",
                    "event.group_event_user",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "survey.group_survey_user",
                ]
            )
            remove_keys.extend(
                [
                    "hr_timesheet.group_hr_timesheet_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_interviewer",
                    "hr_recruitment.group_hr_recruitment_user",
                    "hr_holidays.group_hr_holidays_user",
                    "hr_expense.group_hr_expense_user",
                    "nuvemjr_marketing_agency.group_menu_sales",
                    "project.group_project_manager",
                ]
            )
        elif dept == "Projetos":
            add_keys.extend(
                [
                    "project.group_project_manager",
                    "survey.group_survey_user",
                    "nuvemjr_marketing_agency.group_menu_sales",
                ]
            )
            remove_keys.extend(
                [
                    "hr_timesheet.group_hr_timesheet_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_interviewer",
                    "hr_recruitment.group_hr_recruitment_user",
                    "website.group_website_restricted_editor",
                    "website.group_website_designer",
                    "event.group_event_registration_desk",
                    "event.group_event_user",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "hr_holidays.group_hr_holidays_user",
                    "hr_expense.group_hr_expense_user",
                ]
            )
        elif dept == "Comercial":
            add_keys.append("nuvemjr_marketing_agency.group_menu_sales")
            remove_keys.extend(
                [
                    "hr_timesheet.group_hr_timesheet_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_interviewer",
                    "hr_recruitment.group_hr_recruitment_user",
                    "website.group_website_restricted_editor",
                    "website.group_website_designer",
                    "event.group_event_registration_desk",
                    "event.group_event_user",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "survey.group_survey_user",
                    "hr_holidays.group_hr_holidays_user",
                    "hr_expense.group_hr_expense_user",
                    "project.group_project_manager",
                ]
            )
        elif dept == "Administrativo-Financeiro" or email == "adm.fin@nuvemjr.com.br":
            add_keys.append("hr_expense.group_hr_expense_user")
            remove_keys.extend(
                [
                    "hr_timesheet.group_hr_timesheet_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_interviewer",
                    "hr_recruitment.group_hr_recruitment_user",
                    "website.group_website_restricted_editor",
                    "website.group_website_designer",
                    "event.group_event_registration_desk",
                    "event.group_event_user",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "survey.group_survey_user",
                    "hr_holidays.group_hr_holidays_user",
                    "nuvemjr_marketing_agency.group_menu_sales",
                    "project.group_project_manager",
                ]
            )
        else:
            remove_keys.extend(
                [
                    "hr_timesheet.group_hr_timesheet_user",
                    "hr_timesheet.group_hr_timesheet_approver",
                    "hr.group_hr_user",
                    "hr_recruitment.group_hr_recruitment_interviewer",
                    "hr_recruitment.group_hr_recruitment_user",
                    "website.group_website_restricted_editor",
                    "website.group_website_designer",
                    "event.group_event_registration_desk",
                    "event.group_event_user",
                    "mass_mailing.group_mass_mailing_user",
                    "mass_mailing.group_mass_mailing_campaign",
                    "survey.group_survey_user",
                    "hr_holidays.group_hr_holidays_user",
                    "hr_expense.group_hr_expense_user",
                    "nuvemjr_marketing_agency.group_menu_sales",
                    "project.group_project_manager",
                ]
            )

    cmds = []
    for key in remove_keys:
        if key in grp:
            cmds.append((3, grp[key]))
    for key in add_keys:
        if key in grp:
            cmds.append((4, grp[key]))
    return cmds


def _sync_members(
    rpc,
    csv_path,
    odoo_users_by_login,
    apply_changes,
    default_password,
    stats,
    warnings,
    include_institutional_emails=None,
):
    members, skipped = parse_members_csv(
        csv_path, include_institutional_emails=include_institutional_emails
    )
    stats["members_skipped_institutional"] = len(skipped)

    depts = {r["name"].lower(): r["id"] for r in rpc.search_read("hr.department", [], ["id", "name"])}
    jobs = {r["name"].lower(): r["id"] for r in rpc.search_read("hr.job", [], ["id", "name"])}
    grp = _load_group_ids(rpc)
    _ensure_sales_menu_group(rpc, grp, apply_changes)
    _sync_menu_visibility(rpc, grp, apply_changes)
    if "base.group_system" not in grp:
        warnings.append("Grupo base.group_system nao encontrado no Odoo; diretores nao receberam admin.")

    if apply_changes and "presidente" not in jobs:
        pres_id = rpc.execute(
            "hr.job",
            "create",
            {
                "name": "Presidente",
                "description": (
                    "<p>Presidência Executiva da Nuvem Jr., com atribuições institucionais, "
                    "estratégicas e acesso administrativo completo equivalente aos Diretores.</p>"
                ),
            },
            context=IMPORT_CONTEXT,
        )
        jobs["presidente"] = pres_id

    for m in members:
        if m["department_name"] and m["department_name"].lower() not in depts:
            warnings.append(f"Diretoria ausente no Odoo: '{m['department_name']}'")
        if m["job_name"] and m["job_name"].lower() not in jobs and not (apply_changes and m["job_name"].lower() == "presidente"):
            warnings.append(f"Cargo ausente no Odoo: '{m['job_name']}'")

    directors_by_dept = {}
    for m in members:
        email = m["email"]
        existing_uid = odoo_users_by_login.get(email)
        if not existing_uid:
            found_u = rpc.search_read(
                "res.users",
                ["|", ("login", "=ilike", email), ("email", "=ilike", email)],
                ["id"],
            )
            if found_u:
                existing_uid = found_u[0]["id"]

        group_cmds = _build_member_group_commands(m, grp)
        user_vals = {
            "name": m["name"],
            "login": email,
            "email": email,
            "lang": "pt_BR",
            "tz": "America/Sao_Paulo",
        }
        if group_cmds:
            user_vals["group_ids"] = group_cmds

        if apply_changes:
            if existing_uid:
                rpc.execute("res.users", "write", [existing_uid], user_vals, context=IMPORT_CONTEXT)
                uid = existing_uid
                stats["users_updated"] += 1
            else:
                if default_password:
                    user_vals["password"] = default_password
                uid, created = rpc.upsert_by_xmlid(
                    f"user_{m['slug']}",
                    "res.users",
                    user_vals,
                    context={"no_reset_password": True},
                )
                stats["users_created" if created else "users_updated"] += 1
            odoo_users_by_login[email] = uid
        else:
            stats["users_updated" if existing_uid else "users_created"] += 1
            uid = existing_uid or -1
            if email not in odoo_users_by_login:
                odoo_users_by_login[email] = uid

        if not m["create_employee"]:
            continue

        # Employee sync (only human members)
        dept_id = depts.get(m["department_name"].lower()) if m["department_name"] else None
        job_id = jobs.get(m["job_name"].lower()) if m["job_name"] else None
        existing_emp = []
        if uid and uid > 0:
            existing_emp = rpc.search_read("hr.employee", [("user_id", "=", uid)], ["id"])
        if not existing_emp:
            existing_emp = rpc.search_read("hr.employee", [("work_email", "=ilike", email)], ["id"])

        emp_vals = {
            "name": m["name"],
            "work_email": email,
            "job_title": m["job_name"],
        }
        if uid and uid > 0:
            emp_vals["user_id"] = uid
        if dept_id:
            emp_vals["department_id"] = dept_id
        if job_id:
            emp_vals["job_id"] = job_id

        if apply_changes:
            if existing_emp:
                emp_id = existing_emp[0]["id"]
                rpc.execute("hr.employee", "write", [emp_id], emp_vals, context=IMPORT_CONTEXT)
                stats["employees_updated"] += 1
            else:
                emp_id, emp_created = rpc.upsert_by_xmlid(f"employee_{m['slug']}", "hr.employee", emp_vals)
                stats["employees_created" if emp_created else "employees_updated"] += 1
            if m["job_name"] in ("Diretor", "Presidente") and dept_id:
                directors_by_dept[dept_id] = emp_id
        else:
            stats["employees_updated" if existing_emp else "employees_created"] += 1

    if apply_changes:
        print(
            f"[PROGRESSO] Membros concluidos: users(+{stats['users_created']}/~{stats['users_updated']}), "
            f"employees(+{stats['employees_created']}/~{stats['employees_updated']})",
            flush=True,
        )

    if apply_changes and directors_by_dept:
        for dept_id, emp_id in directors_by_dept.items():
            rpc.execute("hr.department", "write", [dept_id], {"manager_id": emp_id})


def run_loader(args):
    staging_dir = args.staging_dir
    crm_doc = _load_json(os.path.join(staging_dir, "normalized_crm.json"))
    proj_doc = _load_json(os.path.join(staging_dir, "normalized_projects.json"))
    mapping = _load_json(os.path.join(staging_dir, "mapping_template.json"))

    password = args.password or os.environ.get("ODOO_PASSWORD", "").strip()
    if not password:
        raise RuntimeError("Informe --password ou defina ODOO_PASSWORD para conectar via XML-RPC.")

    rpc = OdooRpc(args.url, args.db, args.user, password)

    # Load Odoo reference tables
    crm_stages = {r["name"].lower(): r["id"] for r in rpc.search_read("crm.stage", [], ["id", "name"])}
    crm_tags = {r["name"].lower(): r["id"] for r in rpc.search_read("crm.tag", [], ["id", "name"])}
    proj_stages = {r["name"].lower(): r["id"] for r in rpc.search_read("project.project.stage", [], ["id", "name"])}
    task_stages = {r["name"].lower(): r["id"] for r in rpc.search_read("project.task.type", [], ["id", "name"])}
    proj_tags = {r["name"].lower(): r["id"] for r in rpc.search_read("project.tags", [], ["id", "name"])}

    odoo_users_by_login = {}
    for u in rpc.search_read("res.users", [("active", "=", True)], ["id", "login", "email"]):
        if u.get("login"):
            odoo_users_by_login[u["login"].strip().lower()] = u["id"]
        if u.get("email"):
            odoo_users_by_login[u["email"].strip().lower()] = u["id"]

    crm_stage_map = mapping.get("crm_stage_map") or {}
    cf_map = mapping.get("crm_custom_field_map") or {}
    proj_stage_map = mapping.get("project_stage_map") or {}
    task_stage_map = mapping.get("task_stage_map") or {}
    user_map = mapping.get("user_map") or {}

    warnings = []
    stats = {
        "members_skipped_institutional": 0,
        "users_created": 0,
        "users_updated": 0,
        "employees_created": 0,
        "employees_updated": 0,
        "partners_created": 0,
        "leads_created": 0,
        "leads_updated": 0,
        "projects_created": 0,
        "projects_updated": 0,
        "tasks_created": 0,
        "tasks_updated": 0,
    }

    if args.members_csv and not args.skip_members:
        _sync_members(
            rpc,
            args.members_csv,
            odoo_users_by_login,
            args.apply,
            args.default_password,
            stats,
            warnings,
            include_institutional_emails=args.include_institutional_emails,
        )
        if args.apply:
            for u in rpc.search_read("res.users", [("active", "=", True)], ["id", "login", "email"]):
                if u.get("login"):
                    odoo_users_by_login[u["login"].strip().lower()] = u["id"]
                if u.get("email"):
                    odoo_users_by_login[u["email"].strip().lower()] = u["id"]

    # Validate mappings
    for st_cu, st_odoo in crm_stage_map.items():
        if st_odoo.lower() != "lost" and st_odoo.lower() not in crm_stages:
            warnings.append(f"Estagio CRM ausente no Odoo: '{st_cu}' -> '{st_odoo}'")
    for st_cu, st_odoo in task_stage_map.items():
        if st_odoo.lower() not in task_stages:
            warnings.append(f"Estagio de Tarefa ausente no Odoo: '{st_cu}' -> '{st_odoo}'")

    # 1. Process CRM Leads
    if not args.skip_crm:
        for lead in crm_doc.get("leads") or []:
            target_stage = crm_stage_map.get(lead.get("status", ""), "Novo Lead")
            if target_stage.lower() == "lost":
                continue

            mapped_fields = {}
            extra_cf = []
            for cf_name, cf_val in (lead.get("custom_fields") or {}).items():
                target = cf_map.get(cf_name, "")
                if target:
                    mapped_fields[target] = cf_val
                else:
                    extra_cf.append((cf_name, cf_val))

            partner_name = mapped_fields.get("partner_name") or ""
            email_from = mapped_fields.get("email_from") or ""
            phone = mapped_fields.get("phone") or ""
            partner_id, partner_new = _find_or_create_partner(
                rpc, partner_name, email_from, phone, args.apply
            )
            if partner_new:
                stats["partners_created"] += 1

            stage_id = crm_stages.get(target_stage.lower())
            user_id = _resolve_user_id(lead.get("assignees"), user_map, odoo_users_by_login)
            tag_ids = _ensure_tags(rpc, "crm.tag", lead.get("tags"), crm_tags, args.apply)

            vals = {
                "name": lead["name"],
                "type": "opportunity",
                "description": _format_html_notes(lead.get("description"), extra_cf, lead.get("url")),
            }
            if stage_id:
                vals["stage_id"] = stage_id
            if partner_id:
                vals["partner_id"] = partner_id
            if partner_name:
                vals["partner_name"] = str(partner_name)
            if email_from:
                vals["email_from"] = str(email_from)
            if phone:
                vals["phone"] = str(phone)
            if mapped_fields.get("contact_name"):
                vals["contact_name"] = str(mapped_fields["contact_name"])
            if mapped_fields.get("expected_revenue") not in (None, ""):
                try:
                    vals["expected_revenue"] = float(mapped_fields["expected_revenue"])
                except (TypeError, ValueError):
                    pass
            if lead.get("due_date"):
                vals["date_deadline"] = lead["due_date"]
            if user_id:
                vals["user_id"] = user_id
            if tag_ids:
                vals["tag_ids"] = [(6, 0, tag_ids)]

            xmlid = f"lead_{lead['id']}"
            if args.apply:
                _, created = rpc.upsert_by_xmlid(xmlid, "crm.lead", vals)
                stats["leads_created" if created else "leads_updated"] += 1
            else:
                _, existing_id = rpc.find_by_xmlid(xmlid)
                stats["leads_updated" if existing_id else "leads_created"] += 1

        if args.apply:
            print(
                f"[PROGRESSO] CRM concluido: leads(+{stats['leads_created']}/~{stats['leads_updated']})",
                flush=True,
            )

    # 2. Process Projects and Tasks
    if not args.skip_projects:
        default_task_stage_ids = [
            task_stages[name]
            for name in ("aguardando", "a fazer", "em execução", "aprovação cliente", "concluído")
            if name in task_stages
        ]
        default_proj_stage_name = proj_stage_map.get("default", "Em Andamento")
        default_proj_stage_id = proj_stages.get(default_proj_stage_name.lower())

        for proj in proj_doc.get("projects") or []:
            proj_xmlid = f"project_{proj['external_key']}"
            proj_vals = {
                "name": proj["name"],
                "allow_timesheets": True,
            }
            if default_proj_stage_id:
                proj_vals["stage_id"] = default_proj_stage_id
            if default_task_stage_ids:
                proj_vals["type_ids"] = [(6, 0, default_task_stage_ids)]

            if args.apply:
                proj_id, proj_created = rpc.upsert_by_xmlid(proj_xmlid, "project.project", proj_vals)
                stats["projects_created" if proj_created else "projects_updated"] += 1
            else:
                _, existing_pid = rpc.find_by_xmlid(proj_xmlid)
                proj_id = existing_pid or 0
                stats["projects_updated" if existing_pid else "projects_created"] += 1

            # Pass 1: create new tasks in batches of 50; keep existing ones from xmlid_cache
            cu_task_to_odoo = {}
            tasks = proj.get("tasks") or []
            new_batch = []
            for task in tasks:
                stage_name = task_stage_map.get(task.get("status", ""), "A Fazer")
                stage_id = task_stages.get(stage_name.lower())
                tag_ids = _ensure_tags(rpc, "project.tags", task.get("tags"), proj_tags, args.apply)
                user_ids = []
                for a in task.get("assignees") or []:
                    uid = _resolve_user_id([a], user_map, odoo_users_by_login)
                    if uid and uid not in user_ids:
                        user_ids.append(uid)

                extra = [(k, v) for k, v in (task.get("custom_fields") or {}).items()]
                task_vals = {
                    "name": task["name"],
                    "project_id": proj_id,
                    "description": _format_html_notes(task.get("description"), extra, task.get("url")),
                }
                if stage_id:
                    task_vals["stage_id"] = stage_id
                if task.get("due_date"):
                    task_vals["date_deadline"] = task["due_date"]
                if task.get("time_estimate_hours"):
                    task_vals["allocated_hours"] = float(task["time_estimate_hours"])
                if user_ids:
                    task_vals["user_ids"] = [(6, 0, user_ids)]
                if tag_ids:
                    task_vals["tag_ids"] = [(6, 0, tag_ids)]

                t_xmlid = f"task_{task['id']}"
                existing_model, existing_tid = rpc.find_by_xmlid(t_xmlid)
                if existing_tid and existing_model == "project.task":
                    cu_task_to_odoo[task["id"]] = existing_tid
                    stats["tasks_updated"] += 1
                elif args.apply:
                    new_batch.append((task["id"], t_xmlid, task_vals))
                else:
                    stats["tasks_created"] += 1

            if args.apply and new_batch:
                batch_size = 50
                for start in range(0, len(new_batch), batch_size):
                    chunk = new_batch[start : start + batch_size]
                    created_ids = rpc.execute(
                        "project.task",
                        "create",
                        [item[2] for item in chunk],
                        context=IMPORT_CONTEXT,
                    )
                    imd_vals = []
                    for (cu_id, t_xmlid, _), new_tid in zip(chunk, created_ids):
                        cu_task_to_odoo[cu_id] = new_tid
                        rpc.xmlid_cache[t_xmlid] = ("project.task", new_tid)
                        imd_vals.append(
                            {
                                "module": EXT_MODULE,
                                "name": t_xmlid,
                                "model": "project.task",
                                "res_id": new_tid,
                                "noupdate": True,
                            }
                        )
                        stats["tasks_created"] += 1
                    rpc.execute("ir.model.data", "create", imd_vals)

            # Pass 2: link subtasks to parent_id grouped by parent
            if args.apply:
                children_by_parent = {}
                for task in tasks:
                    parent_cu = task.get("parent_id")
                    if parent_cu and parent_cu in cu_task_to_odoo and task["id"] in cu_task_to_odoo:
                        parent_odoo = cu_task_to_odoo[parent_cu]
                        children_by_parent.setdefault(parent_odoo, []).append(cu_task_to_odoo[task["id"]])
                for parent_odoo, child_ids in children_by_parent.items():
                    rpc.execute(
                        "project.task",
                        "write",
                        child_ids,
                        {"parent_id": parent_odoo},
                        context=IMPORT_CONTEXT,
                    )
                print(
                    f"[PROGRESSO] Projeto '{proj['name']}' concluido ({len(tasks)} tarefas)",
                    flush=True,
                )

    mode_label = "APPLY (gravado)" if args.apply else "DRY-RUN (simulacao sem gravar)"
    print(f"\n=== Resultado {mode_label} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    if warnings:
        print("\nAvisos de mapeamento:")
        for w in warnings:
            print(f"  [AVISO] {w}")


def build_parser():
    parser = argparse.ArgumentParser(description="Load normalized ClickUp staging data into Odoo 20.")
    parser.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    parser.add_argument("--members-csv", default="")
    parser.add_argument(
        "--include-institutional-emails",
        nargs="*",
        default=sorted(DEFAULT_INCLUDED_INSTITUTIONAL_EMAILS),
    )
    parser.add_argument("--default-password", default="")
    parser.add_argument("--skip-members", action="store_true")
    parser.add_argument("--skip-crm", action="store_true")
    parser.add_argument("--skip-projects", action="store_true")
    parser.add_argument("--url", default="http://localhost:8069")
    parser.add_argument("--db", default="nuvemjr-test")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Validate without writing (default).")
    mode.add_argument("--apply", action="store_true", help="Create/update records in Odoo.")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    run_loader(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)

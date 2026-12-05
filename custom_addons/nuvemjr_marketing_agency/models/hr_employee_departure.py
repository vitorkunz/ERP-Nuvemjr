from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import ValidationError


class HrEmployeeDeparture(models.Model):
    _inherit = "hr.employee.departure"

    nuvemjr_outcome = fields.Selection(
        [
            ("alumni", "Alumni (Acesso somente Portal)"),
            ("conselheiro", "Conselheiro (Visualização em tudo)"),
            ("archive", "Arquivar sem acesso (Bloquear login)"),
        ],
        string="Destino do Offboarding",
        required=True,
        default="alumni",
        help=(
            "Alumni: arquiva o funcionário e converte o login para Portal.\n"
            "Conselheiro: mantém o funcionário ativo no Conselho com acesso somente leitura.\n"
            "Arquivar sem acesso: arquiva o funcionário e bloqueia o login do usuário."
        ),
    )
    handover_user_id = fields.Many2one(
        "res.users",
        string="Transferir pendências para",
        domain="[('share', '=', False), ('active', '=', True)]",
        help="Opcional: reatribui tarefas abertas, projetos, leads do CRM e atividades pendentes para outro membro.",
    )
    open_tasks_count = fields.Integer(
        string="Tarefas abertas",
        compute="_compute_pending_items_counts",
    )
    open_leads_count = fields.Integer(
        string="Oportunidades/Leads abertos",
        compute="_compute_pending_items_counts",
    )
    open_activities_count = fields.Integer(
        string="Atividades pendentes",
        compute="_compute_pending_items_counts",
    )

    @api.depends("employee_id.user_id")
    def _compute_pending_items_counts(self):
        Task = self.env["project.task"].sudo()
        Lead = self.env["crm.lead"].sudo()
        Activity = self.env["mail.activity"].sudo()
        for departure in self:
            user = departure.employee_id.user_id
            if not user:
                departure.open_tasks_count = 0
                departure.open_leads_count = 0
                departure.open_activities_count = 0
                continue
            departure.open_tasks_count = Task.search_count(
                [("user_ids", "in", [user.id]), ("is_closed", "=", False)]
            )
            departure.open_leads_count = Lead.search_count(
                [("user_id", "=", user.id), ("active", "=", True), ("stage_id.is_won", "=", False)]
            )
            departure.open_activities_count = Activity.search_count(
                [("user_id", "=", user.id)]
            )

    @api.onchange("departure_reason_id")
    def _onchange_departure_reason_nuvemjr(self):
        conselho_reason = self.env.ref(
            "nuvemjr_marketing_agency.hr_departure_reason_conselho",
            raise_if_not_found=False,
        )
        compulsorio_reason = self.env.ref(
            "nuvemjr_marketing_agency.hr_departure_reason_compulsorio",
            raise_if_not_found=False,
        )
        for departure in self:
            if not departure.departure_reason_id:
                continue
            if conselho_reason and departure.departure_reason_id == conselho_reason:
                departure.nuvemjr_outcome = "conselheiro"
            elif compulsorio_reason and departure.departure_reason_id == compulsorio_reason:
                departure.nuvemjr_outcome = "archive"
            else:
                departure.nuvemjr_outcome = "alumni"

    @api.constrains("employee_id")
    def _check_departure_validity(self):
        """Permite offboarding no mesmo dia da versão inicial e sem contrato formal."""
        emps_with_contract_conflict = self.env["hr.employee"]
        emps_with_version_conflict = self.env["hr.employee"]
        for departure in self:
            active_version_sudo = departure.employee_id.sudo().current_version_id
            if (
                active_version_sudo.contract_date_start
                and active_version_sudo.contract_date_start > departure.departure_date
            ):
                emps_with_contract_conflict += departure.employee_id
            has_valid_version = departure.employee_id.version_ids.filtered(
                lambda v: v.date_version <= departure.departure_date
            )
            if not has_valid_version:
                emps_with_version_conflict += departure.employee_id
        if emps_with_contract_conflict:
            raise ValidationError(
                self.env._(
                    "Departure date is earlier than the start date of the current contract(s) of %s.",
                    ", ".join(emps_with_contract_conflict.mapped("name")),
                )
            )
        if emps_with_version_conflict:
            raise ValidationError(
                self.env._(
                    "There is no valid version starting on or before the departure date for %s.",
                    ", ".join(emps_with_version_conflict.mapped("name")),
                )
            )

    def _transfer_pending_items(self):
        """Reatribui tarefas, projetos, leads e atividades e atualiza vínculos de gestão no RH."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        old_user = employee.user_id.sudo()
        new_user = self.handover_user_id.sudo()
        summary = {"tasks": 0, "projects": 0, "leads": 0, "activities": 0, "hr_links": 0}

        if old_user and new_user and old_user != new_user:
            tasks = self.env["project.task"].sudo().search(
                [("user_ids", "in", [old_user.id]), ("is_closed", "=", False)]
            )
            for task in tasks:
                task.write(
                    {
                        "user_ids": [
                            Command.unlink(old_user.id),
                            Command.link(new_user.id),
                        ]
                    }
                )
            summary["tasks"] = len(tasks)

            projects = self.env["project.project"].sudo().search(
                [("user_id", "=", old_user.id), ("active", "=", True)]
            )
            if projects:
                projects.write({"user_id": new_user.id})
                summary["projects"] = len(projects)

            leads = self.env["crm.lead"].sudo().search(
                [("user_id", "=", old_user.id), ("active", "=", True), ("stage_id.is_won", "=", False)]
            )
            if leads:
                leads.write({"user_id": new_user.id})
                summary["leads"] = len(leads)

            activities = self.env["mail.activity"].sudo().search(
                [("user_id", "=", old_user.id)]
            )
            if activities:
                activities.write({"user_id": new_user.id})
                summary["activities"] = len(activities)

        handover_emp = (
            new_user.employee_ids.filtered("active")[:1] if new_user else self.env["hr.employee"]
        )
        new_emp_id = handover_emp.id if handover_emp and handover_emp != employee else False

        subordinates_parent = self.env["hr.employee"].sudo().search(
            [("parent_id", "=", employee.id), ("id", "!=", employee.id)]
        )
        if subordinates_parent:
            subordinates_parent.write({"parent_id": new_emp_id})
            summary["hr_links"] += len(subordinates_parent)

        subordinates_coach = self.env["hr.employee"].sudo().search(
            [("coach_id", "=", employee.id), ("id", "!=", employee.id)]
        )
        if subordinates_coach:
            subordinates_coach.write({"coach_id": new_emp_id})
            summary["hr_links"] += len(subordinates_coach)

        managed_depts = self.env["hr.department"].sudo().search(
            [("manager_id", "=", employee.id)]
        )
        if managed_depts:
            managed_depts.write({"manager_id": new_emp_id})
            summary["hr_links"] += len(managed_depts)

        return summary

    def _log_offboarding_chatter(self, employee, outcome_label, summary):
        handover_text = (
            self.handover_user_id.name
            if self.handover_user_id
            else "Sem transferência automática"
        )
        body = Markup(
            "<p><strong>Offboarding Nuvem Jr. aplicado</strong></p>"
            "<ul>"
            "<li><strong>Destino:</strong> %(outcome)s</li>"
            "<li><strong>Motivo:</strong> %(reason)s</li>"
            "<li><strong>Responsável de transferência:</strong> %(handover)s</li>"
            "<li><strong>Itens transferidos:</strong> %(tasks)s tarefas, %(projects)s projetos, "
            "%(leads)s oportunidades, %(activities)s atividades, %(hr_links)s vínculos de gestão</li>"
            "</ul>"
        ) % {
            "outcome": outcome_label,
            "reason": self.departure_reason_id.name,
            "handover": handover_text,
            "tasks": summary["tasks"],
            "projects": summary["projects"],
            "leads": summary["leads"],
            "activities": summary["activities"],
            "hr_links": summary["hr_links"],
        }
        employee.sudo().message_post(body=body, subtype_xmlid="mail.mt_note")

    def _apply_alumni_or_archive_departure(self, departure, alumni_job, alumni_dept, summary, archive_user):
        employee = departure.employee_id.sudo()
        user = employee.user_id.sudo()

        employee.version_ids.filtered(lambda v: v.date_version > departure.departure_date).unlink()
        version = employee._get_version(departure.departure_date) or employee.current_version_id
        if version:
            version.with_context(skip_nuvemjr_role_sync=True).write(
                {
                    "job_id": alumni_job.id if alumni_job else version.job_id.id,
                    "department_id": alumni_dept.id if alumni_dept else version.department_id.id,
                }
            )

        if user:
            if archive_user:
                other_active = user.employee_ids.filtered(lambda e: e.active and e.id != employee.id)
                if user.active and not other_active:
                    if user.role_line_ids:
                        user.with_context(skip_nuvemjr_privilege_check=True).write(
                            {"role_line_ids": [Command.clear()]}
                        )
                    user.action_archive()
            else:
                user.action_apply_nuvemjr_alumni_role()

        if employee.active:
            employee.with_context(skip_nuvemjr_role_sync=True).action_archive()

        departure.apply_date = fields.Date.context_today(self)
        label = (
            "Arquivar sem acesso (login bloqueado)"
            if archive_user
            else "Alumni (Portal / acesso ao ERP revogado)"
        )
        departure._log_offboarding_chatter(employee, label, summary)

    def _apply_conselheiro_departure(self, departure, conselheiro_job, conselho_dept, summary):
        employee = departure.employee_id.sudo()
        user = employee.user_id.sudo()
        eff_date = departure.departure_date or fields.Date.context_today(self)

        version_vals = {
            "job_id": conselheiro_job.id if conselheiro_job else False,
            "department_id": conselho_dept.id if conselho_dept else False,
            "departure_id": False,
        }
        if departure.last_contract_date_end is not False:
            version_vals["contract_date_end"] = departure.last_contract_date_end
        emp_ctx = employee.with_context(skip_nuvemjr_role_sync=True)
        existing_same_date = emp_ctx.version_ids.filtered(lambda v: v.date_version == eff_date)[:1]
        if existing_same_date:
            existing_same_date.with_context(skip_nuvemjr_role_sync=True).write(version_vals)
        else:
            new_version = emp_ctx.create_version({"date_version": eff_date})
            new_version.with_context(skip_nuvemjr_role_sync=True).write(version_vals)
        emp_ctx.version_ids.filtered(lambda v: v.departure_id == departure).with_context(
            skip_nuvemjr_role_sync=True
        ).write({"departure_id": False})

        if user:
            user.action_apply_nuvemjr_conselheiro_role()

        departure.apply_date = fields.Date.context_today(self)
        departure._log_offboarding_chatter(
            employee,
            "Conselheiro (Ativo no Conselho — somente leitura + Chatter/Discuss)",
            summary,
        )

    def action_register(self):
        """Aplica o offboarding Nuvem Jr. conforme o destino selecionado."""
        today = fields.Date.context_today(self)
        alumni_job = self.env.ref("nuvemjr_marketing_agency.hr_job_alumni", raise_if_not_found=False)
        alumni_dept = self.env.ref("nuvemjr_marketing_agency.hr_dept_alumni", raise_if_not_found=False)
        conselheiro_job = self.env.ref(
            "nuvemjr_marketing_agency.hr_job_conselheiro", raise_if_not_found=False
        )
        conselho_dept = self.env.ref(
            "nuvemjr_marketing_agency.hr_dept_conselho", raise_if_not_found=False
        )
        role_conselheiro = self.env.ref(
            "nuvemjr_marketing_agency.role_nuvemjr_conselheiro", raise_if_not_found=False
        )
        role_alumni = self.env.ref(
            "nuvemjr_marketing_agency.role_nuvemjr_alumni", raise_if_not_found=False
        )

        departures_to_apply = self._get_departures_to_archive()
        applied_messages = []
        for departure in departures_to_apply:
            apply_date = (
                departure.action_date
                or (departure.departure_date + relativedelta(days=1) if departure.departure_date else False)
                or today
            )
            if apply_date > today:
                raise ValidationError(
                    self.env._(
                        "The apply date isn't reached yet for the departure of %(emp)s.",
                        emp=departure.employee_id.name,
                    )
                )

            emp = departure.employee_id
            if emp.user_id:
                user_sudo = emp.user_id.sudo()
                old_roles = user_sudo.role_line_ids.mapped("role_id")
                if departure.nuvemjr_outcome == "conselheiro":
                    target_roles = role_conselheiro or self.env["res.users.role"]
                elif departure.nuvemjr_outcome == "alumni":
                    target_roles = role_alumni or self.env["res.users.role"]
                else:
                    target_roles = self.env["res.users.role"]
                emp._check_nuvemjr_role_privilege_guard(
                    old_roles, target_roles, target_user=user_sudo
                )

            summary = departure._transfer_pending_items()
            if departure.nuvemjr_outcome == "conselheiro":
                self._apply_conselheiro_departure(
                    departure, conselheiro_job, conselho_dept, summary
                )
                applied_messages.append(
                    f"{departure.employee_id.name}: Conselheiro (somente leitura)"
                )
            elif departure.nuvemjr_outcome == "archive":
                self._apply_alumni_or_archive_departure(
                    departure, alumni_job, alumni_dept, summary, archive_user=True
                )
                applied_messages.append(
                    f"{departure.employee_id.name}: Arquivado sem acesso"
                )
            else:
                self._apply_alumni_or_archive_departure(
                    departure, alumni_job, alumni_dept, summary, archive_user=False
                )
                applied_messages.append(
                    f"{departure.employee_id.name}: Alumni (Portal)"
                )

        next_action = {"type": "ir.actions.act_window_close"}
        if applied_messages:
            next_action = {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Offboarding Nuvem Jr."),
                    "type": "success",
                    "message": "; ".join(applied_messages),
                    "next": next_action,
                },
            }
        return next_action

from odoo import api, fields, models
from odoo.exceptions import UserError


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    nuvemjr_appraisal_count = fields.Integer(
        string="Avaliações",
        compute="_compute_nuvemjr_appraisal_count",
    )

    @api.depends_context("uid")
    def _compute_nuvemjr_appraisal_count(self):
        can_access = self.env.user.has_group("hr_appraisal_oca.group_appraisal_user")
        if not can_access:
            for employee in self:
                employee.nuvemjr_appraisal_count = 0
            return
        data = self.env["hr.appraisal"]._read_group(
            domain=[("employee_id", "in", self.ids)],
            groupby=["employee_id"],
            aggregates=["__count"],
        )
        counts = {emp.id: count for emp, count in data if emp}
        for employee in self:
            employee.nuvemjr_appraisal_count = counts.get(employee.id, 0)

    def action_open_nuvemjr_appraisals(self):
        self.ensure_one()
        return {
            "name": self.env._("Avaliações — %(name)s", name=self.name),
            "type": "ir.actions.act_window",
            "res_model": "hr.appraisal",
            "view_mode": "list,kanban,form",
            "domain": [("employee_id", "=", self.id)],
            "context": dict(self.env.context, default_employee_id=self.id),
        }

    def action_create_nuvemjr_appraisal(self):
        self.ensure_one()
        return {
            "name": self.env._("Nova Avaliação — %(name)s", name=self.name),
            "type": "ir.actions.act_window",
            "res_model": "hr.appraisal",
            "view_mode": "form",
            "target": "current",
            "context": dict(self.env.context, default_employee_id=self.id),
        }

    def action_new_departure(self):
        """Abre o wizard de Offboarding/Desligamento mesmo para membros sem contrato formal."""
        self.ensure_one()
        version_sudo = self.sudo().version_id
        ended_contract_date = version_sudo.contract_date_start and version_sudo.contract_date_end
        if ended_contract_date and ended_contract_date >= fields.Date.context_today(self):
            ended_contract_date = False
        if self.departure_id:
            if self.departure_id.apply_date:
                raise UserError(
                    self.env._(
                        "You can't modify the departure of an employee that has already departed."
                    )
                )
            return {
                "type": "ir.actions.client",
                "tag": "departure_conflict_dialog",
                "params": {
                    "title": self.env._("Departure already configured"),
                    "message": self.env._(
                        "Employee is already configured in a Departure process. \n"
                        "Cancel it before configurating a new End of Collaboration."
                    ),
                    "employee_id": self.id,
                },
            }
        default_reason = self.env.ref(
            "nuvemjr_marketing_agency.hr_departure_reason_fim_gestao",
            raise_if_not_found=False,
        )
        ctx = {
            "default_employee_id": self.id,
        }
        if default_reason:
            ctx["default_departure_reason_id"] = default_reason.id
        if ended_contract_date:
            ctx["default_dismissal_date"] = ended_contract_date
        return {
            "name": self.env._("Offboarding / Desligamento"),
            "res_model": "hr.employee.departure",
            "type": "ir.actions.act_window",
            "views": [(self.env.ref("hr.hr_employee_departure_view_form").id, "form")],
            "view_mode": "form",
            "target": "new",
            "context": ctx,
        }


class HrEmployeePublic(models.Model):
    _inherit = "hr.employee.public"

    nuvemjr_appraisal_count = fields.Integer(
        string="Avaliações",
        compute="_compute_nuvemjr_appraisal_count",
    )
    nuvemjr_appraisal_ids = fields.Many2many(
        comodel_name="hr.appraisal",
        string="Avaliações",
        compute="_compute_nuvemjr_appraisal_ids",
        groups="hr_appraisal_oca.group_appraisal_user",
    )

    @api.depends_context("uid")
    def _compute_nuvemjr_appraisal_count(self):
        can_access = self.env.user.has_group("hr_appraisal_oca.group_appraisal_user")
        if not can_access or not self.ids:
            for employee in self:
                employee.nuvemjr_appraisal_count = 0
            return
        data = self.env["hr.appraisal"]._read_group(
            domain=[("employee_id", "in", self.ids)],
            groupby=["employee_id"],
            aggregates=["__count"],
        )
        counts = {emp.id: count for emp, count in data if emp}
        for employee in self:
            employee.nuvemjr_appraisal_count = counts.get(employee.id, 0)

    @api.depends_context("uid")
    def _compute_nuvemjr_appraisal_ids(self):
        can_access = self.env.user.has_group("hr_appraisal_oca.group_appraisal_user")
        if not can_access or not self.ids:
            for employee in self:
                employee.sudo().nuvemjr_appraisal_ids = False
            return
        appraisals = self.env["hr.appraisal"].search(
            [("employee_id", "in", self.ids)],
            order="date_close desc, id desc",
        )
        by_emp = {}
        for app in appraisals:
            by_emp.setdefault(app.employee_id.id, []).append(app.id)
        for employee in self:
            employee.nuvemjr_appraisal_ids = by_emp.get(employee.id, [])

    def action_open_nuvemjr_appraisals(self):
        self.ensure_one()
        return {
            "name": self.env._("Avaliações — %(name)s", name=self.name),
            "type": "ir.actions.act_window",
            "res_model": "hr.appraisal",
            "view_mode": "list,kanban,form",
            "domain": [("employee_id", "=", self.id)],
            "context": dict(self.env.context, default_employee_id=self.id),
        }

    def action_create_nuvemjr_appraisal(self):
        self.ensure_one()
        return {
            "name": self.env._("Nova Avaliação — %(name)s", name=self.name),
            "type": "ir.actions.act_window",
            "res_model": "hr.appraisal",
            "view_mode": "form",
            "target": "current",
            "context": dict(self.env.context, default_employee_id=self.id),
        }

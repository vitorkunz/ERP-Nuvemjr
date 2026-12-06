from odoo import api, fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    @api.depends("partner_id.company_id", "company_id")
    def _compute_partner_id(self):
        """Preserva o cliente mesmo quando o projeto não está marcado como faturável."""
        for project in self:
            if (
                project.company_id
                and project.partner_id.company_id
                and project.company_id != project.partner_id.company_id
            ):
                project.partner_id = False

    @api.model
    def _get_template_field_blacklist(self):
        """Permite herdar o partner_id definido em modelos de projeto."""
        return [
            field_name
            for field_name in super()._get_template_field_blacklist()
            if field_name != "partner_id"
        ]


class ProjectTemplateCreateWizard(models.TransientModel):
    _inherit = "project.template.create.wizard"

    partner_id = fields.Many2one(
        "res.partner",
        compute="_compute_partner_id",
        store=True,
        readonly=False,
    )

    @api.depends("template_id")
    def _compute_partner_id(self):
        for wizard in self:
            if wizard.template_id.partner_id and not wizard.partner_id:
                wizard.partner_id = wizard.template_id.partner_id

    def _get_template_whitelist_fields(self):
        res = super()._get_template_whitelist_fields()
        if "partner_id" not in res:
            res.append("partner_id")
        return res

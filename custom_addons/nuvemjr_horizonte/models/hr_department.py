from odoo import fields, models


class HrDepartment(models.Model):
    _inherit = "hr.department"

    horizonte_description = fields.Text(
        string="Escopo Estratégico",
        help="Descrição da missão e responsabilidades estratégicas desta diretoria.",
    )
    horizonte_external_slug = fields.Char(
        string="Slug Portal Horizonte",
        index=True,
        help="Identificador externo (ex.: t-comercial) usado na importação/exportação JSON.",
    )

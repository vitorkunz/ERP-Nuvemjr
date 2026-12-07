from odoo import fields, models


class HrDepartment(models.Model):
    _inherit = "hr.department"

    horizonte_color = fields.Char(
        string="Cor no Horizonte",
        default="#2563eb",
        help="Cor institucional usada nos badges e filtros do Planejamento Estratégico.",
    )
    horizonte_icon = fields.Char(
        string="Ícone no Horizonte",
        default="fa-building-o",
        help="Classe de ícone FontAwesome exibida nos cards do Horizonte.",
    )
    horizonte_description = fields.Text(
        string="Escopo Estratégico",
        help="Descrição da missão e responsabilidades estratégicas desta diretoria.",
    )
    horizonte_external_slug = fields.Char(
        string="Slug Portal Horizonte",
        index=True,
        help="Identificador externo (ex.: t-comercial) usado na importação/exportação JSON.",
    )

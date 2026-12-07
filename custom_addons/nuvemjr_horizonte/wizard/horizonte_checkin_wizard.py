from odoo import fields, models


class HorizonteCheckinWizard(models.TransientModel):
    _name = "horizonte.checkin.wizard"
    _description = "Assistente de Check-in Rápido de KPI"

    node_id = fields.Many2one(
        comodel_name="horizonte.node",
        string="KPI / Indicador",
        required=True,
        domain="[('node_type', '=', 'kpi')]",
    )
    unit = fields.Char(related="node_id.unit", string="Unidade", readonly=True)
    baseline = fields.Float(related="node_id.baseline", string="Linha de Base", readonly=True)
    target_value = fields.Float(related="node_id.target_value", string="Meta", readonly=True)
    current_value = fields.Float(related="node_id.current_value", string="Valor Atual", readonly=True)
    direction = fields.Selection(related="node_id.direction", string="Direção", readonly=True)

    new_value = fields.Float(string="Novo Valor Aferido", required=True)
    note = fields.Text(string="Nota / Contexto")

    def action_confirm(self):
        self.ensure_one()
        self.env["horizonte.metric.update"].create(
            {
                "node_id": self.node_id.id,
                "value": self.new_value,
                "note": self.note or False,
                "source": "manual",
            }
        )
        return {"type": "ir.actions.act_window_close"}

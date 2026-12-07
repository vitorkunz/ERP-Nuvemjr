from odoo import api, fields, models


class HorizonteValue(models.Model):
    _name = "horizonte.value"
    _description = "Valor Fundamental da Identidade Organizacional"
    _inherit = ["mail.thread"]
    _order = "sequence, id"

    era_id = fields.Many2one(
        comodel_name="horizonte.era",
        string="Era Estratégica",
        required=True,
        ondelete="cascade",
        index=True,
        default=lambda self: self.env["horizonte.era"].search([("is_current", "=", True)], limit=1),
    )
    name = fields.Char(string="Valor Fundamental", required=True, tracking=True)
    description = fields.Text(string="Descrição")
    color = fields.Char(string="Cor Temática (Hex)", default="#2563eb")
    icon = fields.Char(string="Ícone", default="fa-compass")
    sequence = fields.Integer(string="Ordem", default=10)

    start_year = fields.Integer(
        related="era_id.start_year",
        string="Ano Inicial",
        store=True,
    )
    end_year = fields.Integer(
        related="era_id.end_year",
        string="Ano Final",
        store=True,
    )
    aligned_node_ids = fields.Many2many(
        comodel_name="horizonte.node",
        relation="horizonte_node_value_rel",
        column1="value_id",
        column2="node_id",
        string="Itens Alinhados",
    )
    aligned_count = fields.Integer(
        string="Qtd. Itens Alinhados",
        compute="_compute_aligned_count",
    )
    external_uid = fields.Char(
        string="ID Externo (Valor)",
        index=True,
        copy=False,
    )

    @api.depends("aligned_node_ids")
    def _compute_aligned_count(self):
        for rec in self:
            rec.aligned_count = len(rec.aligned_node_ids)

    def action_open_strategy_lens(self):
        """Abre a Árvore Estratégica já filtrando pela Lente deste Valor."""
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "nuvemjr_horizonte.strategy_board",
            "name": self.env._("Árvore Estratégica — Lente: %s", self.name),
            "params": {"lens_value_id": self.id},
        }

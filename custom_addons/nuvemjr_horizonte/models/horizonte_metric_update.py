from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class HorizonteMetricUpdate(models.Model):
    _name = "horizonte.metric.update"
    _description = "Histórico de Check-ins de KPI"
    _order = "recorded_at desc, id desc"

    node_id = fields.Many2one(
        comodel_name="horizonte.node",
        string="KPI / Indicador",
        required=True,
        ondelete="cascade",
        domain="[('node_type', '=', 'kpi')]",
        index=True,
    )
    value = fields.Float(string="Valor Aferido", required=True)
    note = fields.Text(string="Nota / Contexto")
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="Registrado por",
        default=lambda self: self.env.user,
        ondelete="set null",
    )
    recorded_at = fields.Datetime(
        string="Data do Check-in",
        default=fields.Datetime.now,
        required=True,
        index=True,
    )
    source = fields.Selection(
        selection=[
            ("manual", "Manual"),
            ("odoo_query", "Automático (Odoo)"),
            ("import", "Importação JSON"),
        ],
        string="Origem",
        default="manual",
        required=True,
    )
    external_uid = fields.Char(
        string="ID Externo",
        index=True,
        copy=False,
    )

    @api.constrains("node_id")
    def _check_kpi_node(self):
        for rec in self:
            if rec.node_id and rec.node_id.node_type != "kpi":
                raise ValidationError(
                    self.env._("Check-ins quantitativos só podem ser registrados em nós do tipo KPI.")
                )

    def _sync_latest_to_nodes(self, nodes):
        for node in nodes:
            latest = self.sudo().search(
                [("node_id", "=", node.id)],
                order="recorded_at desc, id desc",
                limit=1,
            )
            if latest:
                node.sudo().with_context(horizonte_from_metric_update=True).write(
                    {"current_value": latest.value}
                )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            node_ids = [v["node_id"] for v in vals_list if v.get("node_id")]
            if node_ids:
                self.env["horizonte.node"].browse(node_ids).check_access("write")

        records = super().create(vals_list)
        if not self.env.context.get("horizonte_from_node_write"):
            self._sync_latest_to_nodes(records.mapped("node_id"))

        if not self.env.context.get("horizonte_skip_chatter"):
            source_labels = dict(self._fields["source"].selection)
            for rec in records:
                unit_str = f" {rec.node_id.unit}" if rec.node_id.unit else ""
                note_html = (
                    Markup("<br/><em>%s</em>") % rec.note if rec.note else Markup("")
                )
                body = Markup(
                    "<p><strong>Check-in (%(source)s):</strong> %(val)s%(unit)s%(note)s</p>"
                ) % {
                    "source": source_labels.get(rec.source, rec.source),
                    "val": f"{rec.value:g}",
                    "unit": unit_str,
                    "note": note_html,
                }
                rec.node_id.sudo().message_post(
                    body=body,
                    author_id=rec.user_id.partner_id.id if rec.user_id else self.env.user.partner_id.id,
                    subtype_xmlid="mail.mt_note",
                )
        return records

    def write(self, vals):
        res = super().write(vals)
        if "value" in vals or "recorded_at" in vals:
            self._sync_latest_to_nodes(self.mapped("node_id"))
        return res

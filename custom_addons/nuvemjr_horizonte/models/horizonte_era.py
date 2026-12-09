from odoo import api, fields, models
from odoo.exceptions import ValidationError


class HorizonteEra(models.Model):
    _name = "horizonte.era"
    _description = "Era Estratégica & Missão Organizacional"
    _inherit = ["mail.thread"]
    _order = "end_year desc nulls first, start_year desc"

    name = fields.Char(
        string="Nome da Era",
        compute="_compute_name",
        precompute=True,
        store=True,
        readonly=False,
        required=True,
        tracking=True,
    )
    start_year = fields.Integer(
        string="Ano Inicial",
        required=True,
        default=lambda self: fields.Date.context_today(self).year,
        tracking=True,
    )
    end_year = fields.Integer(
        string="Ano Final",
        tracking=True,
        help="Deixe vazio (0/vazio) para representar a Era Ativa atual.",
    )
    is_current = fields.Boolean(
        string="Era Ativa",
        compute="_compute_is_current",
        store=True,
    )
    mission_title = fields.Text(
        string="Missão Estratégica",
        required=True,
        tracking=True,
    )
    mission_description = fields.Text(
        string="Contexto da Missão",
    )
    value_ids = fields.One2many(
        comodel_name="horizonte.value",
        inverse_name="era_id",
        string="Valores Fundamentais",
    )
    value_count = fields.Integer(
        string="Qtd. Valores",
        compute="_compute_value_count",
    )
    external_uid = fields.Char(
        string="ID Externo (Missão)",
        index=True,
        copy=False,
    )

    @api.depends("start_year", "end_year")
    def _compute_is_current(self):
        for rec in self:
            rec.is_current = not rec.end_year

    @api.depends("start_year", "end_year")
    def _compute_name(self):
        for rec in self:
            if not rec.start_year:
                rec.name = "Nova Era Estratégica"
            elif not rec.end_year:
                rec.name = f"Era Ativa ({rec.start_year}–Presente)"
            else:
                rec.name = f"Ciclo Estratégico ({rec.start_year}–{rec.end_year})"

    @api.depends("value_ids")
    def _compute_value_count(self):
        for rec in self:
            rec.value_count = len(rec.value_ids)

    @api.constrains("start_year", "end_year")
    def _check_era_years(self):
        all_eras = self.sudo().search([])
        for rec in self:
            if rec.start_year < 1990 or rec.start_year > 2100:
                raise ValidationError(
                    self.env._("Ano inicial inválido para a Era: %s.", rec.start_year)
                )
            if rec.end_year and rec.end_year < rec.start_year:
                raise ValidationError(
                    self.env._(
                        "O ano final (%s) da Era não pode ser anterior ao ano inicial (%s).",
                        rec.end_year,
                        rec.start_year,
                    )
                )
            rec_end = rec.end_year or 9999
            for other in all_eras:
                if other.id == rec.id:
                    continue
                other_end = other.end_year or 9999
                if rec.start_year <= other_end and other.start_year <= rec_end:
                    raise ValidationError(
                        self.env._(
                            "A vigência da Era '%(name)s' (%(s1)s–%(e1)s) sobrepõe a Era '%(other)s' (%(s2)s–%(e2)s).",
                            name=rec.name,
                            s1=rec.start_year,
                            e1=rec.end_year or "Presente",
                            other=other.name,
                            s2=other.start_year,
                            e2=other.end_year or "Presente",
                        )
                    )

    @api.model
    def get_active_for_year(self, year):
        """Retorna a Era ativa para o ano informado (equivalente a getActiveMissionForYear)."""
        eras = self.search([])
        if not eras:
            return self.browse()
        for era in eras:
            if era.start_year <= year <= (era.end_year or 9999):
                return era
        current = eras.filtered("is_current")
        if current:
            return current[0]
        return eras.sorted("start_year", reverse=True)[0]

    def action_open_strategy_board(self):
        self.ensure_one()
        today_year = fields.Date.context_today(self).year
        target_year = (
            today_year
            if self.start_year <= today_year <= (self.end_year or 9999)
            else self.start_year
        )
        search_view = self.env.ref("nuvemjr_horizonte.view_horizonte_node_search", raise_if_not_found=False)
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("OKRs — %s", target_year),
            "res_model": "horizonte.node",
            "view_mode": "hierarchy,kanban,list,form",
            "domain": [("effective_year", "=", target_year)],
            "search_view_id": [search_view.id, "search"] if search_view else False,
        }

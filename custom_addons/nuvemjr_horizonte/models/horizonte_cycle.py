from odoo import api, fields, models


class HorizonteCycle(models.Model):
    _name = "horizonte.cycle"
    _description = "Ciclo Semestral de Planejamento Estratégico"
    _order = "year desc, semester desc"

    code = fields.Char(string="Código", required=True, index=True, help="Ex.: 2026-S1")
    year = fields.Integer(string="Ano", required=True)
    semester = fields.Selection(
        selection=[("1", "1º Semestre (S1)"), ("2", "2º Semestre (S2)")],
        string="Semestre",
        required=True,
        default="1",
    )
    start_date = fields.Date(string="Data de Início", required=True)
    end_date = fields.Date(string="Data de Término", required=True)
    external_uid = fields.Char(
        string="ID Externo (Horizonte)",
        index=True,
        copy=False,
    )

    is_current = fields.Boolean(
        string="Ciclo Atual",
        compute="_compute_time_metrics",
    )
    elapsed_ratio = fields.Float(
        string="Tempo Decorrido (%)",
        compute="_compute_time_metrics",
        digits=(5, 1),
    )
    node_ids = fields.One2many(
        comodel_name="horizonte.node",
        inverse_name="cycle_id",
        string="KRs e KPIs",
    )

    _code_unique = models.Constraint(
        "UNIQUE(code)",
        "O código do ciclo semestral deve ser único.",
    )
    _year_semester_unique = models.Constraint(
        "UNIQUE(year, semester)",
        "Já existe um ciclo cadastrado para este ano e semestre.",
    )
    _date_order_check = models.Constraint(
        "CHECK(end_date > start_date)",
        "A data de término do ciclo deve ser posterior à data de início.",
    )

    @api.depends("code")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.code or f"{rec.year}-S{rec.semester}"

    def get_elapsed_pct(self, ref_date=None):
        """Retorna o percentual de tempo decorrido (0.0 a 100.0) no ciclo."""
        self.ensure_one()
        if not self.start_date or not self.end_date or self.end_date <= self.start_date:
            return 0.0
        today = ref_date or fields.Date.context_today(self)
        if today < self.start_date:
            return 0.0
        if today > self.end_date:
            return 100.0
        total_days = (self.end_date - self.start_date).days
        elapsed_days = (today - self.start_date).days
        return round(min(100.0, max(0.0, (elapsed_days / total_days) * 100.0)), 2)

    @api.depends("start_date", "end_date")
    def _compute_time_metrics(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.start_date and rec.end_date:
                rec.is_current = rec.start_date <= today <= rec.end_date
                rec.elapsed_ratio = rec.get_elapsed_pct(today)
            else:
                rec.is_current = False
                rec.elapsed_ratio = 0.0

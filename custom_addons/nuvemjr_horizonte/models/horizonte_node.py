import logging
from datetime import date, datetime, time

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

ADMIN_ONLY_FIELDS = {
    "auto_metric",
    "last_sync_date",
}


class HorizonteNode(models.Model):
    _name = "horizonte.node"
    _description = "Nó Estratégico (Objetivo, KR ou KPI)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _parent_store = True
    _order = "sequence, id"

    # ── Hierarquia & Núcleo ─────────────────────────────────────────────
    name = fields.Char(string="Título", required=True, tracking=True)
    description = fields.Text(string="Descrição")
    node_type = fields.Selection(
        selection=[
            ("objective", "Objetivo Anual"),
            ("key_result", "Resultado-Chave (KR)"),
            ("kpi", "KPI / Indicador"),
        ],
        string="Tipo",
        required=True,
        default="objective",
        tracking=True,
        index=True,
    )
    parent_id = fields.Many2one(
        comodel_name="horizonte.node",
        string="Item Pai",
        ondelete="cascade",
        index=True,
        tracking=True,
    )
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many(
        comodel_name="horizonte.node",
        inverse_name="parent_id",
        string="Itens Filhos",
    )
    child_count = fields.Integer(
        string="Qtd. Filhos",
        compute="_compute_child_count",
    )
    hierarchy_color = fields.Integer(
        string="Cor Semântica",
        compute="_compute_hierarchy_color",
    )
    status = fields.Selection(
        selection=[
            ("not_started", "Não Iniciado"),
            ("on_track", "No Ritmo"),
            ("at_risk", "Em Risco"),
            ("off_track", "Fora do Ritmo"),
            ("done", "Concluído"),
        ],
        string="Status",
        default="not_started",
        required=True,
        tracking=True,
    )
    weight = fields.Float(string="Peso", default=1.0, required=True)
    sequence = fields.Integer(string="Ordem", default=10)
    external_uid = fields.Char(
        string="ID Externo (Horizonte)",
        index=True,
        copy=False,
    )

    # ── Escopo Temporal ─────────────────────────────────────────────────
    year = fields.Integer(
        string="Ano",
        default=lambda self: fields.Date.context_today(self).year,
        tracking=True,
    )
    cycle_id = fields.Many2one(
        comodel_name="horizonte.cycle",
        string="Ciclo Semestral",
        ondelete="set null",
        tracking=True,
    )
    effective_cycle_id = fields.Many2one(
        comodel_name="horizonte.cycle",
        string="Ciclo Efetivo",
        compute="_compute_effective_cycle",
        store=True,
        recursive=True,
    )
    effective_year = fields.Integer(
        string="Ano Efetivo",
        compute="_compute_effective_year",
        store=True,
        recursive=True,
    )

    # ── Responsabilidade & Alinhamento Cultural ─────────────────────────
    department_ids = fields.Many2many(
        comodel_name="hr.department",
        relation="horizonte_node_department_rel",
        column1="node_id",
        column2="department_id",
        string="Diretorias",
    )
    is_transversal = fields.Boolean(
        string="Todas as Diretorias",
        default=False,
        help="Marca este item como transversal a todas as diretorias da empresa.",
    )
    assignee_ids = fields.Many2many(
        comodel_name="res.users",
        relation="horizonte_node_assignee_rel",
        column1="node_id",
        column2="user_id",
        string="Responsáveis",
    )
    aligned_value_ids = fields.Many2many(
        comodel_name="horizonte.value",
        relation="horizonte_node_value_rel",
        column1="node_id",
        column2="value_id",
        string="Valores Fundamentais",
    )

    effective_department_ids = fields.Many2many(
        comodel_name="hr.department",
        relation="horizonte_node_eff_dept_rel",
        column1="node_id",
        column2="department_id",
        string="Diretorias Efetivas",
        compute="_compute_effective_ownership",
        store=True,
        recursive=True,
    )
    effective_assignee_ids = fields.Many2many(
        comodel_name="res.users",
        relation="horizonte_node_eff_user_rel",
        column1="node_id",
        column2="user_id",
        string="Responsáveis Efetivos",
        compute="_compute_effective_ownership",
        store=True,
        recursive=True,
    )

    # ── Métricas & Check-ins (KPI / Progresso Manual) ───────────────────
    unit = fields.Char(string="Unidade", help="Ex.: R$, %, projetos, dias")
    baseline = fields.Float(string="Linha de Base", default=0.0)
    target_value = fields.Float(string="Meta", default=100.0)
    current_value = fields.Float(string="Valor Atual", default=0.0, tracking=True)
    direction = fields.Selection(
        selection=[
            ("up", "Maior é melhor ↑"),
            ("down", "Menor é melhor ↓"),
        ],
        string="Direção",
        default="up",
    )
    manual_progress = fields.Float(
        string="Progresso Manual (%)",
        default=0.0,
        help="Percentual (0 a 100%) usado quando o Objetivo ou KR não possui itens filhos.",
    )
    metric_update_ids = fields.One2many(
        comodel_name="horizonte.metric.update",
        inverse_name="node_id",
        string="Histórico de Check-ins",
    )
    checkin_count = fields.Integer(
        string="Qtd. Check-ins",
        compute="_compute_checkin_stats",
        store=True,
    )
    last_checkin_date = fields.Datetime(
        string="Último Check-in",
        compute="_compute_checkin_stats",
        store=True,
    )
    days_since_checkin = fields.Integer(
        string="Dias sem Check-in",
        compute="_compute_days_since_checkin",
    )

    # ── Automação Simplificada por Preset (Admin-only) ──────────────────
    auto_metric = fields.Selection(
        selection=[
            ("manual", "Manual (Check-ins)"),
            ("sale_revenue", "Vendas Confirmadas — R$ (Vendas)"),
            ("sale_count", "Pedidos Confirmados — Qtd (Vendas)"),
            ("invoiced_revenue", "Receita Faturada — R$ (Financeiro)"),
            ("crm_won_revenue", "Negócios Ganhos — R$ (CRM)"),
            ("crm_won_count", "Negócios Ganhos — Qtd (CRM)"),
            ("crm_leads_count", "Novos Leads — Qtd (CRM)"),
            ("projects_active", "Projetos Ativos — Qtd (Projetos)"),
            ("hr_active_members", "Membros Efetivos Ativos — Qtd (RH)"),
        ],
        string="Fonte do Indicador",
        default="manual",
        required=True,
    )
    last_sync_date = fields.Datetime(string="Última Sincronização", readonly=True)

    # ── Motor de Progresso & Detecção Temporal de Risco ─────────────────
    progress = fields.Float(
        string="Progresso (%)",
        compute="_compute_progress",
        store=True,
        recursive=True,
        digits=(6, 1),
    )
    expected_pace = fields.Float(
        string="Ritmo Esperado (%)",
        compute="_compute_pace_and_risk",
        store=True,
        digits=(6, 1),
    )
    is_at_risk = fields.Boolean(
        string="Em Risco",
        compute="_compute_pace_and_risk",
        store=True,
        index=True,
    )

    # ── Computes ────────────────────────────────────────────────────────
    @api.depends("child_ids")
    def _compute_child_count(self):
        for rec in self:
            rec.child_count = len(rec.child_ids)

    @api.depends("node_type", "is_at_risk")
    def _compute_hierarchy_color(self):
        for rec in self:
            if rec.is_at_risk:
                rec.hierarchy_color = 1  # Vermelho/Rosa (Odoo danger)
            elif rec.node_type == "objective":
                rec.hierarchy_color = 4  # Azul (Odoo primary)
            elif rec.node_type == "key_result":
                rec.hierarchy_color = 2  # Laranja (Odoo warning/accent)
            else:
                rec.hierarchy_color = 10  # Verde (Odoo success)

    @api.depends("cycle_id", "parent_id.cycle_id", "parent_id.effective_cycle_id")
    def _compute_effective_cycle(self):
        for rec in self:
            rec.effective_cycle_id = rec.cycle_id or rec.parent_id.effective_cycle_id

    @api.depends("year", "effective_cycle_id.year", "parent_id.effective_year")
    def _compute_effective_year(self):
        for rec in self:
            if rec.node_type == "objective":
                rec.effective_year = rec.year or 0
            elif rec.effective_cycle_id:
                rec.effective_year = rec.effective_cycle_id.year
            elif rec.parent_id:
                rec.effective_year = rec.parent_id.effective_year or rec.year or 0
            else:
                rec.effective_year = rec.year or 0

    @api.depends(
        "department_ids",
        "assignee_ids",
        "node_type",
        "parent_id.effective_department_ids",
        "parent_id.effective_assignee_ids",
    )
    def _compute_effective_ownership(self):
        for rec in self:
            if rec.department_ids:
                rec.effective_department_ids = rec.department_ids
            elif rec.node_type == "kpi" and rec.parent_id:
                rec.effective_department_ids = rec.parent_id.effective_department_ids
            else:
                rec.effective_department_ids = self.env["hr.department"]

            if rec.node_type == "kpi" and rec.parent_id:
                rec.effective_assignee_ids = (
                    rec.assignee_ids | rec.parent_id.effective_assignee_ids
                )
            else:
                rec.effective_assignee_ids = rec.assignee_ids

    @api.depends("metric_update_ids.recorded_at")
    def _compute_checkin_stats(self):
        for rec in self:
            updates = rec.metric_update_ids
            rec.checkin_count = len(updates)
            rec.last_checkin_date = max(updates.mapped("recorded_at")) if updates else False

    @api.depends("last_checkin_date")
    def _compute_days_since_checkin(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.last_checkin_date:
                rec.days_since_checkin = max(0, (now - rec.last_checkin_date).days)
            else:
                rec.days_since_checkin = -1

    def _compute_kpi_progress_ratio(self):
        """Calcula o progresso normalizado (0.0 a 1.0) para nós KPI."""
        self.ensure_one()
        if self.node_type != "kpi":
            return 0.0
        baseline = self.baseline if self.baseline is not None else 0.0
        target = self.target_value if self.target_value is not None else 0.0
        current = self.current_value if self.current_value is not None else 0.0
        if baseline == target:
            return 0.0
        raw = (current - baseline) / (target - baseline)
        if self.direction == "down" and target > baseline:
            raw = -raw
        return min(1.0, max(0.0, raw))

    @api.depends(
        "node_type",
        "baseline",
        "target_value",
        "current_value",
        "direction",
        "manual_progress",
        "weight",
        "child_ids.progress",
        "child_ids.weight",
        "child_ids.node_type",
    )
    def _compute_progress(self):
        for rec in self:
            if rec.node_type == "kpi":
                rec.progress = round(rec._compute_kpi_progress_ratio() * 100.0, 2)
            elif rec.node_type in ("key_result", "objective"):
                target_type = "key_result" if rec.node_type == "objective" else "kpi"
                children = rec.child_ids.filtered(lambda c: c.node_type == target_type)
                if rec.node_type == "objective" and not children:
                    children = rec.child_ids.filtered(lambda c: c.node_type == "kpi")
                if not children:
                    rec.progress = round(min(100.0, max(0.0, rec.manual_progress or 0.0)), 2)
                else:
                    total_weight = sum((c.weight or 1.0) for c in children)
                    if total_weight > 0:
                        weighted = sum(c.progress * (c.weight or 1.0) for c in children)
                        rec.progress = round(weighted / total_weight, 2)
                    else:
                        rec.progress = 0.0
            else:
                rec.progress = 0.0

    def _evaluate_pace_and_risk_for_date(self, ref_date=None):
        """Calcula (expected_pace, is_at_risk) para uma data de referência (0..100)."""
        self.ensure_one()
        today = ref_date or fields.Date.context_today(self)
        start_d = None
        end_d = None

        if self.node_type == "objective" and self.year:
            start_d = date(self.year, 1, 1)
            end_d = date(self.year, 12, 31)
        elif self.node_type in ("key_result", "kpi") and self.effective_cycle_id:
            start_d = self.effective_cycle_id.start_date
            end_d = self.effective_cycle_id.end_date

        expected_pace = 0.0
        within_window = False
        if start_d and end_d and end_d > start_d:
            if today < start_d:
                expected_pace = 0.0
            elif today > end_d:
                expected_pace = 100.0
            else:
                within_window = True
                total_days = (end_d - start_d).days
                elapsed_days = (today - start_d).days
                expected_pace = round(min(100.0, max(0.0, (elapsed_days / total_days) * 100.0)), 2)

        if self.status == "done":
            at_risk = False
        elif self.status in ("at_risk", "off_track"):
            at_risk = True
        elif within_window:
            at_risk = (self.progress + 20.0) < expected_pace
        else:
            at_risk = False

        return expected_pace, at_risk

    @api.depends(
        "node_type",
        "status",
        "progress",
        "year",
        "effective_cycle_id.start_date",
        "effective_cycle_id.end_date",
    )
    def _compute_pace_and_risk(self):
        today = fields.Date.context_today(self)
        for rec in self:
            pace, risk = rec._evaluate_pace_and_risk_for_date(today)
            rec.expected_pace = pace
            rec.is_at_risk = risk

    # ── Constraints ─────────────────────────────────────────────────────
    @api.constrains("node_type", "parent_id")
    def _check_hierarchy_invariants(self):
        if self._has_cycle():
            raise ValidationError(
                self.env._("Hierarquia inválida: referência circular detectada nos nós estratégicos.")
            )
        for rec in self:
            if rec.node_type == "objective":
                if rec.parent_id:
                    raise ValidationError(
                        self.env._("Um Objetivo Anual deve ser um nó raiz (sem item pai).")
                    )
            elif rec.node_type == "key_result":
                if not rec.parent_id or rec.parent_id.node_type != "objective":
                    raise ValidationError(
                        self.env._("Um Resultado-Chave (KR) deve pertencer a um Objetivo Anual.")
                    )
            elif rec.node_type == "kpi":
                if not rec.parent_id or rec.parent_id.node_type not in ("key_result", "objective"):
                    raise ValidationError(
                        self.env._(
                            "Um KPI deve estar vinculado a um Resultado-Chave (KR) ou diretamente a um Objetivo Anual."
                        )
                    )

    @api.constrains("weight", "manual_progress")
    def _check_numeric_bounds(self):
        for rec in self:
            if rec.weight <= 0:
                raise ValidationError(self.env._("O peso do item deve ser maior que zero."))
            if rec.manual_progress < 0 or rec.manual_progress > 100:
                raise ValidationError(
                    self.env._("O progresso manual deve estar entre 0%% e 100%%.")
                )

    # ── Helpers de Segurança, RBAC & Check-in Direto ────────────────────
    def _is_horizonte_admin(self):
        return self.env.su or self.env.user.has_group("nuvemjr_horizonte.group_horizonte_admin")

    def _user_department_ids(self):
        user = self.env.user
        depts = user.sudo().employee_public_ids.mapped("department_id").ids
        if not depts and user.sudo().department_id:
            depts = [user.sudo().department_id.id]
        return set(depts)

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self._is_horizonte_admin()
        user_depts = self._user_department_ids()
        for vals in vals_list:
            if not is_admin:
                if any(f in vals for f in ADMIN_ONLY_FIELDS):
                    raise AccessError(
                        self.env._(
                            "Apenas Administradores do Horizonte podem configurar a Fonte Automática do indicador."
                        )
                    )
                if vals.get("node_type", "objective") == "objective":
                    raise AccessError(
                        self.env._(
                            "Apenas Administradores (Diretoria Executiva) podem criar Objetivos Anuais."
                        )
                    )
                if vals.get("node_type") == "key_result" and not vals.get("department_ids") and user_depts:
                    vals["department_ids"] = [Command.set(list(user_depts))]
        return super().create(vals_list)

    def write(self, vals):
        is_admin = self._is_horizonte_admin()
        if not is_admin:
            if any(f in vals for f in ADMIN_ONLY_FIELDS):
                raise AccessError(
                    self.env._(
                        "Apenas Administradores do Horizonte podem alterar a Fonte Automática do indicador."
                    )
                )
            if "node_type" in vals:
                raise AccessError(
                    self.env._("Apenas Administradores podem alterar o tipo do item estratégico.")
                )
            if "parent_id" in vals:
                raise AccessError(
                    self.env._("Apenas Administradores podem mover itens entre Objetivos/KRs.")
                )

        auto_checkin = (
            "current_value" in vals
            and not self.env.context.get("horizonte_from_metric_update")
            and not self.env.context.get("horizonte_skip_auto_checkin")
        )
        old_values = (
            {rec.id: rec.current_value for rec in self if rec.node_type == "kpi"}
            if auto_checkin
            else {}
        )

        res = super().write(vals)

        if auto_checkin and old_values:
            Update = self.env["horizonte.metric.update"].with_context(
                horizonte_from_node_write=True
            )
            for rec in self:
                if rec.id in old_values and abs((rec.current_value or 0.0) - (old_values[rec.id] or 0.0)) > 1e-9:
                    Update.create(
                        {
                            "node_id": rec.id,
                            "value": rec.current_value,
                            "source": "manual",
                        }
                    )
        return res

    # ── Automação Simplificada por Preset ERP ───────────────────────────
    def _get_metric_date_window(self):
        self.ensure_one()
        if self.effective_cycle_id:
            return self.effective_cycle_id.start_date, self.effective_cycle_id.end_date
        if self.effective_year:
            return date(self.effective_year, 1, 1), date(self.effective_year, 12, 31)
        return None, None

    def _evaluate_auto_metric(self):
        self.ensure_one()
        preset = self.auto_metric or "manual"
        if preset == "manual":
            raise UserError(self.env._("Este indicador está configurado como Manual."))

        start_d, end_d = self._get_metric_date_window()

        def dt_bounds(field_name):
            if not (start_d and end_d):
                return []
            start_dt = fields.Datetime.to_string(datetime.combine(start_d, time.min))
            end_dt = fields.Datetime.to_string(datetime.combine(end_d, time.max))
            return [(field_name, ">=", start_dt), (field_name, "<=", end_dt)]

        def d_bounds(field_name):
            if not (start_d and end_d):
                return []
            return [(field_name, ">=", start_d), (field_name, "<=", end_d)]

        def require_model(model_name):
            if model_name not in self.env:
                raise UserError(
                    self.env._("O módulo Odoo necessário (%s) não está instalado.", model_name)
                )
            return self.env[model_name].sudo()

        def sum_field(model, domain, field_name):
            rows = model._read_group(domain, [], [f"{field_name}:sum"])
            return float(rows[0][0] or 0.0) if rows else 0.0

        if preset == "sale_revenue":
            m = require_model("sale.order")
            return sum_field(m, [("state", "=", "sale")] + dt_bounds("date_order"), "amount_total")
        if preset == "sale_count":
            m = require_model("sale.order")
            return float(m.search_count([("state", "=", "sale")] + dt_bounds("date_order")))
        if preset == "invoiced_revenue":
            m = require_model("account.move")
            return sum_field(
                m,
                [("move_type", "=", "out_invoice"), ("state", "=", "posted")] + d_bounds("invoice_date"),
                "amount_total_signed",
            )
        if preset == "crm_won_revenue":
            m = require_model("crm.lead")
            return sum_field(
                m,
                [("type", "=", "opportunity"), ("stage_id.is_won", "=", True)] + dt_bounds("date_closed"),
                "expected_revenue",
            )
        if preset == "crm_won_count":
            m = require_model("crm.lead")
            return float(
                m.search_count(
                    [("type", "=", "opportunity"), ("stage_id.is_won", "=", True)] + dt_bounds("date_closed")
                )
            )
        if preset == "crm_leads_count":
            m = require_model("crm.lead")
            return float(m.search_count(dt_bounds("create_date")))
        if preset == "projects_active":
            m = require_model("project.project")
            dom = [("active", "=", True)]
            if "is_template" in m._fields:
                dom.append(("is_template", "=", False))
            return float(m.search_count(dom))
        if preset == "hr_active_members":
            m = require_model("hr.employee")
            return float(m.search_count([("active", "=", True)]))

        return 0.0

    def action_sync_odoo_metric(self, force=True):
        """Sincroniza o valor atual do KPI a partir do preset ERP selecionado."""
        if not self._is_horizonte_admin():
            raise AccessError(
                self.env._("Apenas Administradores do Horizonte podem sincronizar indicadores automáticos.")
            )
        Update = self.env["horizonte.metric.update"].sudo()
        preset_labels = dict(self._fields["auto_metric"].selection)
        now = fields.Datetime.now()
        synced_count = 0
        for rec in self:
            if rec.node_type != "kpi" or rec.auto_metric == "manual":
                continue
            val = rec._evaluate_auto_metric()
            rec.sudo().write({"last_sync_date": now})
            if force or abs(val - (rec.current_value or 0.0)) > 1e-9 or not rec.metric_update_ids:
                Update.create(
                    {
                        "node_id": rec.id,
                        "value": val,
                        "note": preset_labels.get(rec.auto_metric, rec.auto_metric),
                        "user_id": self.env.user.id,
                        "recorded_at": now,
                        "source": "odoo_query",
                    }
                )
                synced_count += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Sincronização concluída"),
                "message": self.env._(
                    "%s indicador(es) atualizado(s).", synced_count or len(self)
                ),
                "type": "success",
                "sticky": False,
            },
        }

    @api.model
    def _cron_refresh_risk_and_sync_metrics(self):
        """Cron diário: atualiza ritmo/risco temporal e sincroniza KPIs automáticos."""
        all_nodes = self.sudo().search([])
        all_nodes._compute_pace_and_risk()

        auto_kpis = self.sudo().search(
            [
                ("node_type", "=", "kpi"),
                ("auto_metric", "!=", "manual"),
            ]
        )
        for kpi in auto_kpis:
            try:
                with self.env.cr.savepoint():
                    kpi.action_sync_odoo_metric(force=False)
            except Exception as exc:
                _logger.warning("Erro ao sincronizar KPI Horizonte %s (%s): %s", kpi.id, kpi.name, exc)

    # ── Ações UI & Resumo Executivo Nativo ──────────────────────────────
    def action_open_checkin_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Check-in — %s", self.name),
            "res_model": "horizonte.checkin.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_node_id": self.id,
                "default_new_value": self.current_value,
            },
        }

    def action_view_children(self):
        self.ensure_one()
        child_type = "key_result" if self.node_type == "objective" else "kpi"
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Itens Filhos — %s", self.name),
            "res_model": "horizonte.node",
            "view_mode": "list,kanban,form",
            "domain": [("parent_id", "=", self.id)],
            "context": {
                "default_parent_id": self.id,
                "default_node_type": child_type,
                "default_year": self.effective_year or fields.Date.context_today(self).year,
                "default_cycle_id": self.effective_cycle_id.id if self.effective_cycle_id else False,
            },
        }

    @api.model
    def get_dashboard_summary(self, domain=None):
        """Retorna os contadores de Progresso Geral, por Objetivo e Risco para o cabeçalho OWL 3."""
        matched = self.search(domain or [])
        if domain:
            root_ids = set()
            for n in matched:
                if n.node_type == "objective":
                    root_ids.add(n.id)
                elif n.parent_path:
                    try:
                        root_ids.add(int(n.parent_path.split("/")[0]))
                    except ValueError:
                        pass
            objectives = self.search(
                [("id", "in", list(root_ids)), ("node_type", "=", "objective")],
                order="sequence asc, id asc",
            )
        else:
            objectives = self.search(
                [("node_type", "=", "objective")],
                order="sequence asc, id asc",
            )

        total_w = sum((o.weight or 1.0) for o in objectives)
        overall_progress = (
            round(sum(o.progress * (o.weight or 1.0) for o in objectives) / total_w, 1)
            if total_w > 0
            else 0.0
        )

        years = [o.year for o in objectives if o.year]
        target_year = max(years) if years else fields.Date.context_today(self).year
        era = self.env["horizonte.era"].get_active_for_year(target_year)

        return {
            "overall_progress": overall_progress,
            "era_name": era.name if era else "",
            "mission_title": era.mission_title if era else "",
            "objectives": [
                {
                    "id": o.id,
                    "name": o.name,
                    "year": o.year,
                    "progress": round(o.progress, 1),
                    "kr_count": len(o.child_ids.filtered(lambda c: c.node_type == "key_result")),
                    "is_at_risk": o.is_at_risk,
                }
                for o in objectives
            ],
            "counts": {
                "objectives": len(objectives),
                "key_results": len(matched.filtered(lambda n: n.node_type == "key_result")),
                "kpis": len(matched.filtered(lambda n: n.node_type == "kpi")),
                "at_risk": len(matched.filtered("is_at_risk")),
            },
        }

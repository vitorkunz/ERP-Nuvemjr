import ast
import json
import logging
from datetime import date

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain

_logger = logging.getLogger(__name__)

ADMIN_ONLY_FIELDS = {
    "metric_source",
    "query_model_id",
    "query_domain",
    "query_aggregation",
    "query_field_id",
    "query_auto_sync",
    "last_sync_date",
    "last_sync_error",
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
    color = fields.Char(string="Cor (Hex)", default="#0058bd")
    icon = fields.Char(string="Ícone")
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
    quarter = fields.Selection(
        selection=[("1", "Q1"), ("2", "Q2"), ("3", "Q3"), ("4", "Q4")],
        string="Trimestre",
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

    # Campos armazenados para herança de permissão/filtro de KPIs filhos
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
    sparkline_json = fields.Text(
        string="Dados do Sparkline",
        compute="_compute_sparkline_json",
    )

    # ── Automação Opcional via Consulta Odoo (Admin-only) ───────────────
    metric_source = fields.Selection(
        selection=[
            ("manual", "Check-in Manual"),
            ("odoo_query", "Consulta Automática Odoo"),
        ],
        string="Fonte da Métrica",
        default="manual",
        required=True,
    )
    query_model_id = fields.Many2one(
        comodel_name="ir.model",
        string="Modelo Odoo",
        ondelete="set null",
        domain="[('transient', '=', False)]",
    )
    query_model_name = fields.Char(
        related="query_model_id.model",
        string="Nome Técnico do Modelo",
        readonly=True,
    )
    query_domain = fields.Char(
        string="Filtro (Domain)",
        default="[]",
        help="Lista de domínio Odoo válida, ex.: [('state', '=', 'sale')]",
    )
    query_aggregation = fields.Selection(
        selection=[
            ("count", "Contagem de Registros"),
            ("sum", "Soma de Campo"),
            ("avg", "Média de Campo"),
        ],
        string="Agregação",
        default="count",
    )
    query_field_id = fields.Many2one(
        comodel_name="ir.model.fields",
        string="Campo Numérico",
        ondelete="set null",
        domain=(
            "[('model_id', '=', query_model_id), "
            "('ttype', 'in', ('integer', 'float', 'monetary')), "
            "('store', '=', True)]"
        ),
    )
    query_auto_sync = fields.Boolean(
        string="Sincronizar Diariamente",
        default=False,
    )
    last_sync_date = fields.Datetime(string="Última Sincronização", readonly=True)
    last_sync_error = fields.Char(string="Último Erro de Sincronização", readonly=True)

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

    @api.depends(
        "node_type",
        "baseline",
        "target_value",
        "current_value",
        "direction",
        "metric_update_ids.recorded_at",
        "metric_update_ids.value",
        "metric_update_ids.note",
    )
    def _compute_sparkline_json(self):
        for rec in self:
            if rec.node_type != "kpi":
                rec.sparkline_json = False
                continue
            updates = rec.metric_update_ids.sorted(key=lambda u: (u.recorded_at, u.id))
            points = [
                {
                    "date": fields.Datetime.to_string(u.recorded_at)[:10],
                    "value": u.value,
                    "note": u.note or "",
                }
                for u in updates
            ]
            rec.sparkline_json = json.dumps(
                {
                    "baseline": rec.baseline or 0.0,
                    "target": rec.target_value or 0.0,
                    "current": rec.current_value or 0.0,
                    "unit": rec.unit or "",
                    "direction": rec.direction or "up",
                    "points": points,
                }
            )

    def _compute_kpi_progress_ratio(self):
        """Porta exatamente kpiProgress() de src/lib/progress.ts (retorna 0.0 a 1.0)."""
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

    @api.constrains("metric_source", "query_model_id", "query_domain", "query_aggregation", "query_field_id")
    def _check_odoo_query_config(self):
        for rec in self:
            if rec.metric_source != "odoo_query":
                continue
            if not rec.query_model_id:
                raise ValidationError(
                    self.env._("Selecione um Modelo Odoo para a consulta automática.")
                )
            if rec.query_model_id.transient or rec.query_model_id.model not in self.env:
                raise ValidationError(
                    self.env._("O modelo selecionado não é válido para consulta automática.")
                )
            rec._parse_safe_domain()
            if rec.query_aggregation in ("sum", "avg"):
                if not rec.query_field_id or rec.query_field_id.model_id != rec.query_model_id:
                    raise ValidationError(
                        self.env._(
                            "Selecione um campo numérico armazenado do modelo escolhido para Soma/Média."
                        )
                    )
                if not rec.query_field_id.store or rec.query_field_id.ttype not in (
                    "integer",
                    "float",
                    "monetary",
                ):
                    raise ValidationError(
                        self.env._("O campo selecionado precisa ser numérico e armazenado no banco.")
                    )

    # ── Helpers de Segurança & RBAC ─────────────────────────────────────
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
                            "Apenas Administradores do Horizonte podem configurar consultas automáticas Odoo."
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
                        "Apenas Administradores do Horizonte podem alterar configurações de consulta automática Odoo."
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
        return super().write(vals)

    # ── Consulta Automática Odoo ────────────────────────────────────────
    def _parse_safe_domain(self):
        self.ensure_one()
        raw_text = (self.query_domain or "[]").strip()
        if not raw_text:
            return []
        try:
            parsed = ast.literal_eval(raw_text)
        except (ValueError, SyntaxError) as exc:
            raise ValidationError(
                self.env._(
                    "Domínio inválido em '%(name)s': use apenas uma lista literal Python válida. Erro: %(err)s",
                    name=self.name,
                    err=exc,
                )
            ) from exc

        if not isinstance(parsed, (list, tuple)):
            raise ValidationError(
                self.env._("O filtro (domain) deve ser uma lista Python, ex.: [('active', '=', True)].")
            )
        domain_list = list(parsed)
        for token in domain_list:
            if token in ("&", "|", "!"):
                continue
            if (
                isinstance(token, (list, tuple))
                and len(token) == 3
                and isinstance(token[0], str)
                and isinstance(token[1], str)
            ):
                continue
            raise ValidationError(
                self.env._(
                    "Token inválido no domínio: %r. Use apenas operadores '&', '|', '!' e triplas (campo, operador, valor).",
                    token,
                )
            )
        try:
            target_model = self.env[self.query_model_id.model].sudo()
            Domain(domain_list).validate(target_model)
        except Exception as exc:
            raise ValidationError(
                self.env._("Domínio incompatível com o modelo %(m)s: %(e)s", m=self.query_model_id.model, e=exc)
            ) from exc
        return domain_list

    def _evaluate_odoo_query(self):
        self.ensure_one()
        if self.metric_source != "odoo_query" or not self.query_model_id:
            raise ValidationError(self.env._("KPI não configurado para consulta automática Odoo."))
        domain = self._parse_safe_domain()
        target_model = self.env[self.query_model_id.model].sudo()
        agg = self.query_aggregation or "count"
        if agg == "count":
            return float(target_model.search_count(domain))
        field_name = self.query_field_id.name
        rows = target_model._read_group(domain, [], [f"{field_name}:{agg}"])
        if rows and rows[0][0] is not None:
            return float(rows[0][0])
        return 0.0

    def action_sync_odoo_metric(self, force=True):
        """Executa a consulta Odoo configurada e registra um check-in no histórico."""
        if not self._is_horizonte_admin():
            raise AccessError(
                self.env._("Apenas Administradores do Horizonte podem executar sincronização de consulta Odoo.")
            )
        Update = self.env["horizonte.metric.update"].sudo()
        now = fields.Datetime.now()
        synced_count = 0
        for rec in self:
            if rec.node_type != "kpi" or rec.metric_source != "odoo_query":
                continue
            val = rec._evaluate_odoo_query()
            rec.sudo().write({"last_sync_date": now, "last_sync_error": False})
            if force or abs(val - (rec.current_value or 0.0)) > 1e-9 or not rec.metric_update_ids:
                Update.create(
                    {
                        "node_id": rec.id,
                        "value": val,
                        "note": self.env._(
                            "Sincronização automática Odoo (%s · %s)",
                            rec.query_model_id.model,
                            rec.query_aggregation,
                        ),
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
                "title": self.env._("Sincronização Odoo concluída"),
                "message": self.env._(
                    "%s indicador(es) atualizado(s) com sucesso.", synced_count or len(self)
                ),
                "type": "success",
                "sticky": False,
            },
        }

    @api.model
    def _cron_refresh_risk_and_sync_metrics(self):
        """Cron diário: atualiza ritmo/risco temporal e sincroniza KPIs com Consulta Odoo ativa."""
        all_nodes = self.sudo().search([])
        all_nodes._compute_pace_and_risk()

        auto_kpis = self.sudo().search(
            [
                ("node_type", "=", "kpi"),
                ("metric_source", "=", "odoo_query"),
                ("query_auto_sync", "=", True),
            ]
        )
        for kpi in auto_kpis:
            try:
                with self.env.cr.savepoint():
                    kpi.action_sync_odoo_metric(force=False)
            except Exception as exc:
                _logger.warning("Erro ao sincronizar KPI Horizonte %s (%s): %s", kpi.id, kpi.name, exc)
                kpi.write({"last_sync_error": str(exc)[:250]})

    # ── Ações UI & RPC para o Quadro Estratégico OWL 3 ──────────────────
    def action_open_checkin_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Registrar Check-in — %s", self.name),
            "res_model": "horizonte.checkin.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_node_id": self.id,
                "default_new_value": self.current_value,
            },
        }

    @api.model
    def get_strategy_board_data(self):
        """Retorna todo o estado necessário para a Árvore Estratégica OWL 3 em 1 chamada."""
        user = self.env.user
        is_admin = self._is_horizonte_admin()
        is_contributor = is_admin or user.has_group("nuvemjr_horizonte.group_horizonte_contributor")
        user_depts = self._user_department_ids()

        cycles = [
            {
                "id": c.id,
                "code": c.code,
                "year": c.year,
                "semester": int(c.semester),
                "start_date": fields.Date.to_string(c.start_date),
                "end_date": fields.Date.to_string(c.end_date),
                "is_current": c.is_current,
                "elapsed_ratio": c.elapsed_ratio,
            }
            for c in self.env["horizonte.cycle"].search([], order="year asc, semester asc")
        ]

        all_nodes = self.search([], order="sequence asc, id asc")
        used_dept_ids = set(all_nodes.mapped("department_ids").ids)
        departments = []
        for d in self.env["hr.department"].sudo().search([], order="name asc"):
            if (
                d.horizonte_external_slug
                or d.id in used_dept_ids
                or d.name not in ("Conselho", "Alumni")
            ):
                departments.append(
                    {
                        "id": d.id,
                        "name": d.name,
                        "color": d.horizonte_color or "#2563eb",
                        "icon": d.horizonte_icon or "fa-building-o",
                        "description": d.horizonte_description or "",
                        "slug": d.horizonte_external_slug or "",
                    }
                )

        users = [
            {
                "id": u.id,
                "name": u.name,
                "department_id": u.department_id.id if u.department_id else False,
            }
            for u in self.env["res.users"]
            .sudo()
            .search([("share", "=", False), ("active", "=", True)], order="name asc")
        ]

        eras = [
            {
                "id": e.id,
                "name": e.name,
                "start_year": e.start_year,
                "end_year": e.end_year or False,
                "is_current": e.is_current,
                "mission_title": e.mission_title,
                "mission_description": e.mission_description or "",
            }
            for e in self.env["horizonte.era"].search([])
        ]

        values = [
            {
                "id": v.id,
                "era_id": v.era_id.id,
                "name": v.name,
                "description": v.description or "",
                "color": v.color or "#2563eb",
                "icon": v.icon or "fa-compass",
                "start_year": v.start_year,
                "end_year": v.end_year or False,
            }
            for v in self.env["horizonte.value"].search([])
        ]

        nodes_payload = []
        for n in all_nodes:
            eff_dept_ids = n.effective_department_ids.ids
            eff_user_ids = n.effective_assignee_ids.ids
            can_edit = bool(
                is_admin
                or (
                    is_contributor
                    and n.node_type in ("key_result", "kpi")
                    and (
                        user.id in eff_user_ids
                        or bool(user_depts.intersection(eff_dept_ids))
                    )
                )
            )
            nodes_payload.append(
                {
                    "id": n.id,
                    "parent_id": n.parent_id.id if n.parent_id else False,
                    "node_type": n.node_type,
                    "name": n.name,
                    "description": n.description or "",
                    "color": n.color or "#0058bd",
                    "icon": n.icon or "",
                    "year": n.year or False,
                    "quarter": int(n.quarter) if n.quarter else False,
                    "cycle_id": n.cycle_id.id if n.cycle_id else False,
                    "effective_cycle_id": n.effective_cycle_id.id if n.effective_cycle_id else False,
                    "effective_year": n.effective_year or False,
                    "status": n.status,
                    "weight": n.weight,
                    "sequence": n.sequence,
                    "is_transversal": n.is_transversal,
                    "department_ids": n.department_ids.ids,
                    "effective_department_ids": eff_dept_ids,
                    "assignee_ids": n.assignee_ids.ids,
                    "effective_assignee_ids": eff_user_ids,
                    "aligned_value_ids": n.aligned_value_ids.ids,
                    "unit": n.unit or "",
                    "baseline": n.baseline,
                    "target_value": n.target_value,
                    "current_value": n.current_value,
                    "direction": n.direction or "up",
                    "manual_progress": n.manual_progress,
                    "metric_source": n.metric_source,
                    "last_sync_date": fields.Datetime.to_string(n.last_sync_date) if n.last_sync_date else False,
                    "last_sync_error": n.last_sync_error or "",
                    "progress": n.progress,
                    "expected_pace": n.expected_pace,
                    "is_at_risk": n.is_at_risk,
                    "checkin_count": n.checkin_count,
                    "last_checkin_date": (
                        fields.Datetime.to_string(n.last_checkin_date) if n.last_checkin_date else False
                    ),
                    "days_since_checkin": n.days_since_checkin,
                    "can_edit": can_edit,
                }
            )

        return {
            "permissions": {
                "is_admin": is_admin,
                "is_contributor": is_contributor,
                "user_id": user.id,
                "user_department_ids": list(user_depts),
            },
            "cycles": cycles,
            "departments": departments,
            "users": users,
            "eras": eras,
            "values": values,
            "nodes": nodes_payload,
        }

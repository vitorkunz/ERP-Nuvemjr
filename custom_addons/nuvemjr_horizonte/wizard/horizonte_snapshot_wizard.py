import base64
import json
import unicodedata
from datetime import datetime, timezone

from odoo import Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import file_open


def _normalize_text(value):
    text = (value or "").strip().lower()
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _parse_iso_dt(value):
    if not value:
        return fields.Datetime.now()
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    raw = str(value).strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return fields.Datetime.now()


class HorizonteSnapshotWizard(models.TransientModel):
    _name = "horizonte.snapshot.wizard"
    _description = "Importação / Exportação Snapshot JSON (Portal Horizonte)"

    mode = fields.Selection(
        selection=[
            ("export", "Exportar Snapshot JSON"),
            ("import", "Importar Snapshot JSON"),
        ],
        string="Operação",
        default="export",
        required=True,
    )
    import_strategy = fields.Selection(
        selection=[
            ("merge", "Mesclar / Atualizar por ID Externo (Seguro)"),
            ("replace", "Substituir Todos os Dados Estratégicos"),
        ],
        string="Modo de Importação",
        default="merge",
        required=True,
    )
    confirm_replace = fields.Boolean(
        string="Confirmo que desejo remover Eras, Valores, OKRs e Check-ins atuais antes de importar",
        default=False,
    )
    json_file = fields.Binary(string="Arquivo Snapshot (.json)")
    json_filename = fields.Char(string="Nome do Arquivo")
    export_file = fields.Binary(string="Snapshot Gerado", readonly=True)
    export_filename = fields.Char(string="Nome do Download", readonly=True)
    preview_report = fields.Text(string="Pré-visualização / Resultado", readonly=True)

    def _ensure_admin(self):
        if not (
            self.env.su
            or self.env.user.has_group("nuvemjr_horizonte.group_horizonte_admin")
        ):
            raise AccessError(
                self.env._("Apenas Administradores do Horizonte podem importar snapshots ou templates.")
            )

    def _return_self_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Importar / Exportar Snapshot JSON"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def _decode_snapshot(self):
        self.ensure_one()
        if not self.json_file:
            raise UserError(self.env._("Selecione um arquivo JSON ou carregue o Template Padrão primeiro."))
        try:
            val = self.json_file
            raw = val.content if hasattr(val, "content") else base64.b64decode(val)
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValidationError(self.env._("Arquivo JSON inválido: %s", exc)) from exc
        if not isinstance(data, dict) or "nodes" not in data:
            raise ValidationError(
                self.env._("O JSON não segue o formato DatabaseSnapshot do Portal Horizonte (chave 'nodes' ausente).")
            )
        return data

    def _build_team_and_user_maps(self, data):
        Department = self.env["hr.department"].sudo()
        Users = self.env["res.users"].sudo()

        depts = Department.search([])
        dept_by_slug = {
            d.horizonte_external_slug: d
            for d in depts
            if d.horizonte_external_slug
        }
        dept_by_norm = {_normalize_text(d.name): d for d in depts}

        team_map = {}
        transversal_team_ids = set()
        unmatched_teams = []
        for team in data.get("teams") or []:
            tid = team.get("id")
            tname = team.get("name") or ""
            norm = _normalize_text(tname)
            if tid == "t-todas" or "todas" in norm or "geral" in norm:
                transversal_team_ids.add(tid)
                continue
            dept = dept_by_slug.get(tid) or dept_by_norm.get(norm)
            if not dept:
                for d_norm, d_rec in dept_by_norm.items():
                    if norm and (norm in d_norm or d_norm in norm):
                        dept = d_rec
                        break
            if dept:
                team_map[tid] = dept
            else:
                unmatched_teams.append(f"{tname} ({tid})")

        users = Users.search([("active", "=", True)])
        user_by_email = {}
        for u in users:
            for candidate in (u.login, u.email, u.partner_id.email):
                if candidate:
                    user_by_email[candidate.strip().lower()] = u

        user_map = {}
        unmatched_users = []
        for prof in data.get("profiles") or []:
            pid = prof.get("id")
            email = (prof.get("email") or "").strip().lower()
            user = user_by_email.get(email) if email else None
            if user:
                user_map[pid] = user
            elif email:
                unmatched_users.append(f"{prof.get('name') or pid} <{email}>")

        return team_map, transversal_team_ids, unmatched_teams, user_map, unmatched_users

    # ── Exportação ──────────────────────────────────────────────────────
    def action_export_snapshot(self):
        self.ensure_one()
        cycles = self.env["horizonte.cycle"].search([], order="year asc, semester asc")
        eras = self.env["horizonte.era"].search([], order="start_year asc")
        values = self.env["horizonte.value"].search([], order="sequence asc, id asc")
        nodes = self.env["horizonte.node"].search([], order="sequence asc, id asc")
        updates = self.env["horizonte.metric.update"].search([], order="recorded_at asc, id asc")
        departments = self.env["hr.department"].sudo().search([], order="name asc")
        users = self.env["res.users"].sudo().search([("share", "=", False), ("active", "=", True)])

        used_depts = set(nodes.mapped("department_ids").ids)
        teams_json = []
        dept_ext_id = {}
        for d in departments:
            if d.horizonte_external_slug or d.id in used_depts or d.name not in ("Conselho", "Alumni"):
                tid = d.horizonte_external_slug or f"dept-{d.id}"
                dept_ext_id[d.id] = tid
                teams_json.append(
                    {
                        "id": tid,
                        "name": d.name,
                        "description": d.horizonte_description or None,
                        "color": d.horizonte_color or "#2563eb",
                        "icon": d.horizonte_icon or None,
                        "created_at": fields.Datetime.to_string(d.create_date).replace(" ", "T") + "Z",
                    }
                )
        if any(n.is_transversal for n in nodes):
            teams_json.append(
                {
                    "id": "t-todas",
                    "name": "Todas as Diretorias",
                    "description": "Processos e objetivos transversais a todas as diretorias.",
                    "color": "#64748b",
                    "created_at": "2026-01-01T00:00:00.000Z",
                }
            )

        profiles_json = [
            {
                "id": f"user-{u.id}",
                "name": u.name,
                "email": u.email or u.login,
                "role": (
                    "admin"
                    if u.has_group("nuvemjr_horizonte.group_horizonte_admin")
                    else "member"
                    if u.has_group("nuvemjr_horizonte.group_horizonte_contributor")
                    else "viewer"
                ),
                "color": "#3080F9",
                "created_at": fields.Datetime.to_string(u.create_date).replace(" ", "T") + "Z",
            }
            for u in users
        ]
        user_ext_id = {u.id: f"user-{u.id}" for u in users}

        cycle_ext_id = {}
        cycles_json = []
        for c in cycles:
            cid = c.external_uid or f"cyc-{c.code.lower()}"
            cycle_ext_id[c.id] = cid
            cycles_json.append(
                {
                    "id": cid,
                    "code": c.code,
                    "year": c.year,
                    "semester": int(c.semester),
                    "start_date": fields.Date.to_string(c.start_date),
                    "end_date": fields.Date.to_string(c.end_date),
                    "created_at": fields.Datetime.to_string(c.create_date).replace(" ", "T") + "Z",
                }
            )

        nodes_json = []
        era_ext_id = {}
        for era in eras:
            eid = era.external_uid or f"era-{era.id}"
            era_ext_id[era.id] = eid
            nodes_json.append(
                {
                    "id": eid,
                    "parent_id": None,
                    "tree": "identity",
                    "type": "mission",
                    "title": era.mission_title,
                    "description": era.mission_description or None,
                    "year": None,
                    "quarter": None,
                    "cycle_id": None,
                    "start_year": era.start_year,
                    "end_year": era.end_year or None,
                    "status": "on_track",
                    "weight": 1,
                    "sort_order": 0,
                    "unit": None,
                    "baseline": None,
                    "target_value": None,
                    "current_value": None,
                    "direction": None,
                    "manual_progress": None,
                    "created_by": None,
                    "created_at": fields.Datetime.to_string(era.create_date).replace(" ", "T") + "Z",
                    "updated_at": fields.Datetime.to_string(era.write_date).replace(" ", "T") + "Z",
                }
            )

        value_ext_id = {}
        for val in values:
            vid = val.external_uid or f"val-{val.id}"
            value_ext_id[val.id] = vid
            nodes_json.append(
                {
                    "id": vid,
                    "parent_id": era_ext_id.get(val.era_id.id),
                    "tree": "identity",
                    "type": "value",
                    "title": val.name,
                    "description": val.description or None,
                    "color": val.color or "#2563eb",
                    "icon": val.icon or None,
                    "year": None,
                    "quarter": None,
                    "cycle_id": None,
                    "start_year": val.start_year,
                    "end_year": val.end_year or None,
                    "status": "on_track",
                    "weight": 1,
                    "sort_order": val.sequence,
                    "unit": None,
                    "baseline": None,
                    "target_value": None,
                    "current_value": None,
                    "direction": None,
                    "manual_progress": None,
                    "created_by": None,
                    "created_at": fields.Datetime.to_string(val.create_date).replace(" ", "T") + "Z",
                    "updated_at": fields.Datetime.to_string(val.write_date).replace(" ", "T") + "Z",
                }
            )

        node_ext_id = {}
        for n in nodes:
            node_ext_id[n.id] = n.external_uid or f"node-{n.id}"

        node_assignees_json = []
        node_teams_json = []
        node_values_json = []

        for n in nodes:
            nid = node_ext_id[n.id]
            nodes_json.append(
                {
                    "id": nid,
                    "parent_id": node_ext_id.get(n.parent_id.id) if n.parent_id else None,
                    "tree": "strategy",
                    "type": n.node_type,
                    "title": n.name,
                    "description": n.description or None,
                    "color": n.color or None,
                    "icon": n.icon or None,
                    "year": n.year or None,
                    "quarter": int(n.quarter) if n.quarter else None,
                    "cycle_id": cycle_ext_id.get(n.cycle_id.id) if n.cycle_id else None,
                    "start_year": None,
                    "end_year": None,
                    "status": n.status,
                    "weight": n.weight,
                    "sort_order": n.sequence,
                    "unit": n.unit or None,
                    "baseline": n.baseline if n.node_type == "kpi" else None,
                    "target_value": n.target_value if n.node_type == "kpi" else None,
                    "current_value": n.current_value if n.node_type == "kpi" else None,
                    "direction": n.direction if n.node_type == "kpi" else None,
                    "manual_progress": (
                        round((n.manual_progress or 0.0) / 100.0, 4)
                        if n.node_type != "kpi" and n.manual_progress
                        else None
                    ),
                    "created_by": user_ext_id.get(n.create_uid.id) if n.create_uid else None,
                    "created_at": fields.Datetime.to_string(n.create_date).replace(" ", "T") + "Z",
                    "updated_at": fields.Datetime.to_string(n.write_date).replace(" ", "T") + "Z",
                }
            )
            for u in n.assignee_ids:
                if u.id in user_ext_id:
                    node_assignees_json.append({"node_id": nid, "user_id": user_ext_id[u.id]})
            for d in n.department_ids:
                if d.id in dept_ext_id:
                    node_teams_json.append({"node_id": nid, "team_id": dept_ext_id[d.id]})
            if n.is_transversal:
                node_teams_json.append({"node_id": nid, "team_id": "t-todas"})
            for v in n.aligned_value_ids:
                if v.id in value_ext_id:
                    node_values_json.append({"node_id": nid, "value_id": value_ext_id[v.id]})

        metric_updates_json = [
            {
                "id": mu.external_uid or f"mu-{mu.id}",
                "node_id": node_ext_id.get(mu.node_id.id),
                "value": mu.value,
                "note": mu.note or None,
                "user_id": user_ext_id.get(mu.user_id.id) if mu.user_id else None,
                "created_at": fields.Datetime.to_string(mu.recorded_at).replace(" ", "T") + "Z",
            }
            for mu in updates
            if mu.node_id.id in node_ext_id
        ]

        snapshot = {
            "version": 4,
            "exported_at": fields.Datetime.to_string(fields.Datetime.now()).replace(" ", "T") + "Z",
            "profiles": profiles_json,
            "teams": teams_json,
            "team_members": [],
            "cycles": cycles_json,
            "nodes": nodes_json,
            "node_assignees": node_assignees_json,
            "node_teams": node_teams_json,
            "node_values": node_values_json,
            "metric_updates": metric_updates_json,
        }
        today_str = fields.Date.to_string(fields.Date.context_today(self))
        payload = json.dumps(snapshot, indent=2, ensure_ascii=False).encode("utf-8")
        self.write(
            {
                "export_file": base64.b64encode(payload).decode("ascii"),
                "export_filename": f"horizonte-okrs-export-{today_str}.json",
                "preview_report": (
                    f"Exportação concluída: {len(cycles_json)} ciclos, {len(eras)} eras, "
                    f"{len(values)} valores, {len(nodes)} itens estratégicos e "
                    f"{len(metric_updates_json)} check-ins."
                ),
            }
        )
        return self._return_self_wizard()

    # ── Importação & Pré-visualização ───────────────────────────────────
    def action_load_template_seed(self):
        self._ensure_admin()
        self.ensure_one()
        with file_open("nuvemjr_horizonte/data/seed_portal_horizonte.json", "rb") as fp:
            raw = fp.read()
        self.write(
            {
                "mode": "import",
                "json_file": base64.b64encode(raw).decode("ascii"),
                "json_filename": "seed_portal_horizonte.json",
            }
        )
        return self.action_preview_import()

    def action_preview_import(self):
        self._ensure_admin()
        self.ensure_one()
        data = self._decode_snapshot()
        nodes = data.get("nodes") or []
        missions = [n for n in nodes if n.get("type") == "mission"]
        values = [n for n in nodes if n.get("type") == "value"]
        objectives = [n for n in nodes if n.get("type") == "objective"]
        krs = [n for n in nodes if n.get("type") == "key_result"]
        kpis = [n for n in nodes if n.get("type") == "kpi"]

        team_map, transversal_ids, unmatched_teams, user_map, unmatched_users = (
            self._build_team_and_user_maps(data)
        )

        lines = [
            f"Arquivo: {self.json_filename or 'snapshot.json'} (versão {data.get('version', '?')})",
            f"• Ciclos Semestrais: {len(data.get('cycles') or [])}",
            f"• Eras / Missões: {len(missions)}",
            f"• Valores Fundamentais: {len(values)}",
            f"• Objetivos Anuais: {len(objectives)}",
            f"• Resultados-Chave (KRs): {len(krs)}",
            f"• KPIs / Indicadores: {len(kpis)}",
            f"• Check-ins históricos: {len(data.get('metric_updates') or [])}",
            f"• Diretorias mapeadas: {len(team_map)} (+ {len(transversal_ids)} transversal)",
        ]
        if unmatched_teams:
            lines.append(f"  [Aviso] Times sem correspondência: {', '.join(unmatched_teams)}")
        lines.append(f"• Usuários mapeados por e-mail: {len(user_map)}")
        if unmatched_users:
            lines.append(
                f"  [Aviso] Perfis sem usuário Odoo correspondente: {', '.join(unmatched_users[:8])}"
                + ("..." if len(unmatched_users) > 8 else "")
            )
        self.preview_report = "\n".join(lines)
        return self._return_self_wizard()

    def action_execute_import(self):
        self._ensure_admin()
        self.ensure_one()
        if self.import_strategy == "replace" and not self.confirm_replace:
            raise UserError(
                self.env._("Marque a caixa de confirmação para substituir todos os dados estratégicos atuais.")
            )

        data = self._decode_snapshot()
        team_map, transversal_team_ids, _, user_map, _ = self._build_team_and_user_maps(data)

        Cycle = self.env["horizonte.cycle"].sudo()
        Era = self.env["horizonte.era"].sudo()
        Value = self.env["horizonte.value"].sudo()
        Node = self.env["horizonte.node"].sudo().with_context(horizonte_skip_chatter=True)
        Update = self.env["horizonte.metric.update"].sudo().with_context(horizonte_skip_chatter=True)

        if self.import_strategy == "replace":
            Update.search([]).unlink()
            Node.search([]).unlink()
            Value.search([]).unlink()
            Era.search([]).unlink()

        # 1. Ciclos
        cycle_map = {}
        for c_data in data.get("cycles") or []:
            cid = c_data.get("id")
            code = c_data.get("code")
            existing = Cycle.search(
                ["|", ("external_uid", "=", cid), ("code", "=", code)], limit=1
            )
            vals = {
                "code": code,
                "year": int(c_data["year"]),
                "semester": str(c_data["semester"]),
                "start_date": c_data["start_date"],
                "end_date": c_data["end_date"],
                "external_uid": cid,
            }
            if existing:
                existing.write(vals)
                cycle_map[cid] = existing
            else:
                cycle_map[cid] = Cycle.create(vals)

        nodes = data.get("nodes") or []

        # 2. Eras / Missões
        era_map = {}
        missions = sorted(
            [n for n in nodes if n.get("type") == "mission"],
            key=lambda x: (x.get("start_year") or 0, x.get("sort_order") or 0),
        )
        for m in missions:
            mid = m.get("id")
            start_y = int(m.get("start_year") or 2026)
            end_y = int(m["end_year"]) if m.get("end_year") else False
            existing = Era.search(
                ["|", ("external_uid", "=", mid), "&", ("start_year", "=", start_y), ("end_year", "=", end_y)],
                limit=1,
            )
            vals = {
                "start_year": start_y,
                "end_year": end_y,
                "mission_title": m.get("title") or "Missão",
                "mission_description": m.get("description") or False,
                "external_uid": mid,
            }
            if existing:
                existing.write(vals)
                era_map[mid] = existing
            else:
                era_map[mid] = Era.create(vals)

        # 3. Valores Fundamentais
        value_map = {}
        fallback_era = Era.search([("is_current", "=", True)], limit=1) or Era.search([], limit=1)
        for v in sorted(
            [n for n in nodes if n.get("type") == "value"],
            key=lambda x: (x.get("sort_order") or 0, x.get("id") or ""),
        ):
            vid = v.get("id")
            parent_era = era_map.get(v.get("parent_id")) or fallback_era
            if not parent_era:
                parent_era = Era.create(
                    {
                        "start_year": int(v.get("start_year") or 2026),
                        "end_year": int(v["end_year"]) if v.get("end_year") else False,
                        "mission_title": "Missão Organizacional",
                    }
                )
            existing = Value.search([("external_uid", "=", vid)], limit=1)
            vals = {
                "era_id": parent_era.id,
                "name": v.get("title") or "Valor",
                "description": v.get("description") or False,
                "color": v.get("color") or "#2563eb",
                "icon": v.get("icon") or "fa-compass",
                "sequence": int(v.get("sort_order") or 10),
                "external_uid": vid,
            }
            if existing:
                existing.write(vals)
                value_map[vid] = existing
            else:
                value_map[vid] = Value.create(vals)

        # Pré-indexar relacionamentos N:N
        assignees_by_node = {}
        for na in data.get("node_assignees") or []:
            u = user_map.get(na.get("user_id"))
            if u:
                assignees_by_node.setdefault(na["node_id"], []).append(u.id)

        depts_by_node = {}
        transversal_nodes = set()
        for nt in data.get("node_teams") or []:
            tid = nt.get("team_id")
            nid = nt.get("node_id")
            if tid in transversal_team_ids:
                transversal_nodes.add(nid)
            elif tid in team_map:
                depts_by_node.setdefault(nid, []).append(team_map[tid].id)

        values_by_node = {}
        for nv in data.get("node_values") or []:
            v = value_map.get(nv.get("value_id"))
            if v:
                values_by_node.setdefault(nv["node_id"], []).append(v.id)

        # 4. Nós Estratégicos (topológico: objective -> key_result -> kpi)
        strategy_nodes = [
            n
            for n in nodes
            if n.get("tree") == "strategy"
            or n.get("type") in ("objective", "key_result", "kpi")
        ]
        type_order = {"objective": 0, "key_result": 1, "kpi": 2}
        strategy_nodes.sort(
            key=lambda x: (type_order.get(x.get("type"), 9), x.get("sort_order") or 0, x.get("id") or "")
        )

        node_map = {}
        for n in strategy_nodes:
            nid = n.get("id")
            ntype = n.get("type")
            parent_rec = node_map.get(n.get("parent_id"))
            cycle_rec = cycle_map.get(n.get("cycle_id"))
            raw_mp = n.get("manual_progress")
            mp_pct = 0.0
            if raw_mp is not None:
                mp_val = float(raw_mp)
                mp_pct = mp_val * 100.0 if mp_val <= 1.0 else min(100.0, mp_val)

            vals = {
                "node_type": ntype,
                "parent_id": parent_rec.id if parent_rec else False,
                "name": n.get("title") or "Sem título",
                "description": n.get("description") or False,
                "color": n.get("color") or "#0058bd",
                "icon": n.get("icon") or False,
                "year": int(n["year"]) if n.get("year") else (cycle_rec.year if cycle_rec else False),
                "quarter": str(n["quarter"]) if n.get("quarter") else False,
                "cycle_id": cycle_rec.id if cycle_rec else False,
                "status": n.get("status") or "not_started",
                "weight": float(n.get("weight") or 1.0),
                "sequence": int(n.get("sort_order") or 10),
                "is_transversal": nid in transversal_nodes,
                "unit": n.get("unit") or False,
                "baseline": float(n["baseline"]) if n.get("baseline") is not None else 0.0,
                "target_value": float(n["target_value"]) if n.get("target_value") is not None else 100.0,
                "current_value": float(n["current_value"]) if n.get("current_value") is not None else 0.0,
                "direction": n.get("direction") or "up",
                "manual_progress": mp_pct,
                "department_ids": [Command.set(depts_by_node.get(nid, []))],
                "assignee_ids": [Command.set(assignees_by_node.get(nid, []))],
                "aligned_value_ids": [Command.set(values_by_node.get(nid, []))],
                "external_uid": nid,
            }
            existing = Node.search([("external_uid", "=", nid)], limit=1)
            if existing:
                existing.write(vals)
                node_map[nid] = existing
            else:
                node_map[nid] = Node.create(vals)

        # 5. Check-ins históricos
        imported_updates = 0
        for mu in data.get("metric_updates") or []:
            mu_id = mu.get("id")
            node_rec = node_map.get(mu.get("node_id"))
            if not node_rec or node_rec.node_type != "kpi":
                continue
            author = user_map.get(mu.get("user_id"))
            vals = {
                "node_id": node_rec.id,
                "value": float(mu["value"]),
                "note": mu.get("note") or False,
                "user_id": author.id if author else self.env.user.id,
                "recorded_at": _parse_iso_dt(mu.get("created_at")),
                "source": "import",
                "external_uid": mu_id,
            }
            existing = Update.search([("external_uid", "=", mu_id)], limit=1) if mu_id else Update.browse()
            if existing:
                existing.write(vals)
            else:
                Update.create(vals)
            imported_updates += 1

        self.preview_report = (
            f"Importação concluída com sucesso!\n"
            f"• Ciclos: {len(cycle_map)}\n"
            f"• Eras / Missões: {len(era_map)}\n"
            f"• Valores: {len(value_map)}\n"
            f"• Itens Estratégicos (Objetivos/KRs/KPIs): {len(node_map)}\n"
            f"• Check-ins: {imported_updates}"
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Snapshot importado com sucesso"),
                "message": self.env._(
                    "%s itens estratégicos e %s check-ins importados.",
                    len(node_map),
                    imported_updates,
                ),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

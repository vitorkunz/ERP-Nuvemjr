import base64
import json
from datetime import date

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHorizonte(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Cycle = cls.env["horizonte.cycle"]
        cls.Era = cls.env["horizonte.era"]
        cls.Value = cls.env["horizonte.value"]
        cls.Node = cls.env["horizonte.node"]
        cls.Update = cls.env["horizonte.metric.update"]

        cls.dept_comercial = cls.env["hr.department"].create(
            {"name": "Horizonte Test Comercial"}
        )
        cls.dept_marketing = cls.env["hr.department"].create(
            {"name": "Horizonte Test Marketing"}
        )

        grp_admin = cls.env.ref("nuvemjr_horizonte.group_horizonte_admin")
        grp_contrib = cls.env.ref("nuvemjr_horizonte.group_horizonte_contributor")
        grp_viewer = cls.env.ref("nuvemjr_horizonte.group_horizonte_viewer")
        grp_user = cls.env.ref("base.group_user")

        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.user_admin = Users.create(
            {
                "name": "Hz Test Admin",
                "login": "hz_test_admin@nuvemjr.local",
                "email": "hz_test_admin@nuvemjr.local",
                "group_ids": [Command.set([grp_admin.id])],
            }
        )
        cls.user_comercial = Users.create(
            {
                "name": "Hz Test Comercial",
                "login": "hz_test_comercial@nuvemjr.local",
                "email": "hz_test_comercial@nuvemjr.local",
                "group_ids": [Command.set([grp_contrib.id])],
            }
        )
        cls.user_marketing = Users.create(
            {
                "name": "Hz Test Marketing",
                "login": "hz_test_marketing@nuvemjr.local",
                "email": "hz_test_marketing@nuvemjr.local",
                "group_ids": [Command.set([grp_contrib.id])],
            }
        )
        cls.user_viewer = Users.create(
            {
                "name": "Hz Test Viewer",
                "login": "hz_test_viewer@nuvemjr.local",
                "email": "hz_test_viewer@nuvemjr.local",
                "group_ids": [Command.set([grp_viewer.id])],
            }
        )
        cls.user_outsider = Users.create(
            {
                "name": "Hz Test Outsider",
                "login": "hz_test_outsider@nuvemjr.local",
                "email": "hz_test_outsider@nuvemjr.local",
                "group_ids": [Command.set([grp_user.id])],
            }
        )

        cls.env["hr.employee"].create(
            {
                "name": "Hz Emp Comercial",
                "user_id": cls.user_comercial.id,
                "department_id": cls.dept_comercial.id,
            }
        )
        cls.env["hr.employee"].create(
            {
                "name": "Hz Emp Marketing",
                "user_id": cls.user_marketing.id,
                "department_id": cls.dept_marketing.id,
            }
        )

        cls.cycle_s2 = cls.env.ref("nuvemjr_horizonte.cycle_2026_s2")

    def test_01_kpi_and_weighted_rollup_progress(self):
        obj = self.Node.create(
            {"node_type": "objective", "name": "Obj Rollup", "year": 2026}
        )
        kr1 = self.Node.create(
            {"node_type": "key_result", "name": "KR 1", "parent_id": obj.id, "weight": 1.0}
        )
        kr2 = self.Node.create(
            {
                "node_type": "key_result",
                "name": "KR 2",
                "parent_id": obj.id,
                "weight": 3.0,
                "manual_progress": 80.0,
            }
        )
        kpi_up = self.Node.create(
            {
                "node_type": "kpi",
                "name": "KPI Up",
                "parent_id": kr1.id,
                "baseline": 100.0,
                "target_value": 200.0,
                "current_value": 150.0,
                "direction": "up",
            }
        )
        self.assertAlmostEqual(kpi_up.progress, 50.0, places=1)
        self.assertAlmostEqual(kr1.progress, 50.0, places=1)
        self.assertAlmostEqual(kr2.progress, 80.0, places=1)
        self.assertAlmostEqual(obj.progress, 72.5, places=1)

        kpi_down = self.Node.create(
            {
                "node_type": "kpi",
                "name": "KPI Down",
                "parent_id": kr1.id,
                "baseline": 60.0,
                "target_value": 40.0,
                "current_value": 45.0,
                "direction": "down",
            }
        )
        self.assertAlmostEqual(kpi_down.progress, 75.0, places=1)

        obj_direct = self.Node.create(
            {"node_type": "objective", "name": "Obj Direct KPI", "year": 2026}
        )
        self.Node.create(
            {
                "node_type": "kpi",
                "name": "Direct KPI",
                "parent_id": obj_direct.id,
                "baseline": 0.0,
                "target_value": 100.0,
                "current_value": 42.0,
                "direction": "up",
            }
        )
        self.assertAlmostEqual(obj_direct.progress, 42.0, places=1)

    def test_02_temporal_at_risk_detection(self):
        obj = self.Node.create(
            {
                "node_type": "objective",
                "name": "Obj Temporal",
                "year": 2026,
                "manual_progress": 20.0,
                "status": "on_track",
            }
        )
        kr = self.Node.create(
            {
                "node_type": "key_result",
                "name": "KR S2",
                "parent_id": obj.id,
                "cycle_id": self.cycle_s2.id,
                "manual_progress": 10.0,
                "status": "on_track",
            }
        )
        oct_18 = date(2026, 10, 18)
        obj_pace, obj_risk = obj._evaluate_pace_and_risk_for_date(oct_18)
        kr_pace, kr_risk = kr._evaluate_pace_and_risk_for_date(oct_18)

        self.assertGreater(obj_pace, 75.0)
        self.assertTrue(obj_risk)
        self.assertGreater(kr_pace, 55.0)
        self.assertTrue(kr_risk)

        kr.status = "done"
        _, kr_risk_done = kr._evaluate_pace_and_risk_for_date(oct_18)
        self.assertFalse(kr_risk_done)

        kr.write({"status": "at_risk", "manual_progress": 95.0})
        _, kr_risk_manual = kr._evaluate_pace_and_risk_for_date(oct_18)
        self.assertTrue(kr_risk_manual)

    def test_03_hierarchy_and_era_constraints(self):
        obj = self.Node.create({"node_type": "objective", "name": "Obj Parent", "year": 2026})
        kr = self.Node.create({"node_type": "key_result", "name": "KR Child", "parent_id": obj.id})

        with self.assertRaises(ValidationError):
            self.Node.create(
                {"node_type": "objective", "name": "Bad Obj", "year": 2026, "parent_id": obj.id}
            )
        with self.assertRaises(ValidationError):
            self.Node.create(
                {"node_type": "key_result", "name": "Bad KR", "parent_id": kr.id}
            )

        era = self.Era.create(
            {"start_year": 2010, "end_year": 2012, "mission_title": "Era 2010-2012"}
        )
        self.assertEqual(era.name, "Ciclo Estratégico (2010–2012)")
        with self.assertRaises(ValidationError):
            self.Era.create(
                {"start_year": 2011, "end_year": 2014, "mission_title": "Overlap Era"}
            )

    def test_04_checkin_ledger_and_direct_edit(self):
        obj = self.Node.create({"node_type": "objective", "name": "Obj Checkin", "year": 2026})
        kr = self.Node.create({"node_type": "key_result", "name": "KR Checkin", "parent_id": obj.id})
        kpi = self.Node.create(
            {
                "node_type": "kpi",
                "name": "KPI Faturamento",
                "parent_id": kr.id,
                "unit": "R$",
                "baseline": 0.0,
                "target_value": 1000.0,
                "current_value": 100.0,
            }
        )
        before_msgs = len(kpi.message_ids)
        self.Update.create(
            {
                "node_id": kpi.id,
                "value": 600.0,
                "note": "Fechamento de contrato",
            }
        )
        self.assertAlmostEqual(kpi.current_value, 600.0)
        self.assertAlmostEqual(kpi.progress, 60.0)
        self.assertAlmostEqual(obj.progress, 60.0)
        self.assertEqual(kpi.checkin_count, 1)
        self.assertGreater(len(kpi.message_ids), before_msgs)

        # Direct inline edit on current_value should auto-create a check-in without recursion
        kpi.write({"current_value": 800.0})
        self.assertAlmostEqual(kpi.progress, 80.0)
        self.assertAlmostEqual(obj.progress, 80.0)
        self.assertEqual(kpi.checkin_count, 2)

    def test_05_auto_metric_presets_and_safety(self):
        obj = self.Node.create({"node_type": "objective", "name": "Obj Preset", "year": 2026})
        kr = self.Node.create(
            {
                "node_type": "key_result",
                "name": "KR Preset",
                "parent_id": obj.id,
                "department_ids": [Command.set([self.dept_comercial.id])],
            }
        )
        active_emp_count = self.env["hr.employee"].sudo().search_count([("active", "=", True)])
        kpi_hr = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "kpi",
                "name": "Membros Ativos",
                "parent_id": kr.id,
                "baseline": 0.0,
                "target_value": float(max(active_emp_count, 1)),
                "auto_metric": "hr_active_members",
            }
        )
        kpi_hr.with_user(self.user_admin).action_sync_odoo_metric(force=True)
        self.assertAlmostEqual(kpi_hr.current_value, float(active_emp_count))
        self.assertTrue(kpi_hr.last_sync_date)

        # Contributor cannot alter auto_metric preset
        with self.assertRaises(AccessError):
            kpi_hr.with_user(self.user_comercial).write({"auto_metric": "manual"})

    def test_06_json_snapshot_import_export_roundtrip(self):
        wiz = (
            self.env["horizonte.snapshot.wizard"]
            .with_user(self.user_admin)
            .create({"mode": "import", "import_strategy": "replace", "confirm_replace": True})
        )
        wiz.action_load_template_seed()
        self.assertIn("Objetivos Anuais: 2", wiz.preview_report)
        self.assertIn("Resultados-Chave (KRs): 32", wiz.preview_report)
        self.assertIn("KPIs / Indicadores: 32", wiz.preview_report)

        wiz.action_execute_import()
        self.assertEqual(self.Node.search_count([("node_type", "=", "objective")]), 2)
        self.assertEqual(self.Node.search_count([("node_type", "=", "key_result")]), 32)
        self.assertEqual(self.Node.search_count([("node_type", "=", "kpi")]), 32)
        self.assertGreaterEqual(self.Era.search_count([]), 2)
        self.assertGreaterEqual(self.Value.search_count([]), 6)
        self.assertGreater(self.Node.search_count([("is_transversal", "=", True)]), 0)

        export_wiz = (
            self.env["horizonte.snapshot.wizard"]
            .with_user(self.user_viewer)
            .create({"mode": "export"})
        )
        export_wiz.action_export_snapshot()
        self.assertTrue(export_wiz.export_file)
        raw_export = (
            export_wiz.export_file.content
            if hasattr(export_wiz.export_file, "content")
            else base64.b64decode(export_wiz.export_file)
        )
        exported = json.loads(raw_export.decode("utf-8"))
        self.assertEqual(exported["version"], 4)
        self.assertGreaterEqual(len(exported["nodes"]), 74)

    def test_07_rbac_matrix(self):
        obj = self.Node.with_user(self.user_admin).create(
            {"node_type": "objective", "name": "Obj RBAC", "year": 2026}
        )
        kr_com = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "key_result",
                "name": "KR Comercial",
                "parent_id": obj.id,
                "department_ids": [Command.set([self.dept_comercial.id])],
            }
        )
        kr_mkt = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "key_result",
                "name": "KR Marketing",
                "parent_id": obj.id,
                "department_ids": [Command.set([self.dept_marketing.id])],
            }
        )
        kpi_com = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "kpi",
                "name": "KPI Comercial",
                "parent_id": kr_com.id,
                "baseline": 0.0,
                "target_value": 100.0,
            }
        )
        kpi_mkt = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "kpi",
                "name": "KPI Marketing",
                "parent_id": kr_mkt.id,
                "baseline": 0.0,
                "target_value": 100.0,
            }
        )

        # Comercial Contributor: edit KR/KPI, direct current_value edit, inline metric_update edit
        kr_com.with_user(self.user_comercial).write({"manual_progress": 55.0})
        new_kpi = self.Node.with_user(self.user_comercial).create(
            {"node_type": "kpi", "name": "KPI Comercial Extra", "parent_id": kr_com.id}
        )
        self.assertEqual(new_kpi.effective_department_ids, self.dept_comercial)
        mu = self.Update.with_user(self.user_comercial).create(
            {"node_id": kpi_com.id, "value": 30.0, "note": "Check-in Comercial"}
        )
        mu.with_user(self.user_comercial).write({"value": 35.0})
        self.assertAlmostEqual(kpi_com.current_value, 35.0)

        # Comercial Contributor: blocked on Marketing KR/KPI, Objectives, Deletion
        with self.assertRaises(AccessError):
            kr_mkt.with_user(self.user_comercial).write({"manual_progress": 10.0})
        with self.assertRaises(AccessError):
            self.Update.with_user(self.user_comercial).create(
                {"node_id": kpi_mkt.id, "value": 10.0}
            )
        with self.assertRaises(AccessError):
            self.Node.with_user(self.user_comercial).create(
                {"node_type": "objective", "name": "Forbidden Obj", "year": 2026}
            )
        with self.assertRaises(AccessError):
            kr_com.with_user(self.user_comercial).unlink()

        # Viewer: can read, cannot write/create
        self.assertEqual(kr_com.with_user(self.user_viewer).name, "KR Comercial")
        with self.assertRaises(AccessError):
            kr_com.with_user(self.user_viewer).write({"manual_progress": 99.0})

        # Outsider: zero access
        with self.assertRaises(AccessError):
            self.Node.with_user(self.user_outsider).search([])

        # Conselheiro: read + Chatter comment
        conselheiro_role = self.env.ref(
            "nuvemjr_marketing_agency.role_nuvemjr_conselheiro", raise_if_not_found=False
        )
        if conselheiro_role:
            cons_user = self.env["res.users"].with_context(no_reset_password=True).create(
                {
                    "name": "Hz Test Conselheiro",
                    "login": "hz_test_cons@nuvemjr.local",
                    "email": "hz_test_cons@nuvemjr.local",
                    "role_line_ids": [Command.create({"role_id": conselheiro_role.id})],
                }
            )
            cons_user.set_groups_from_roles(force=True)
            self.assertEqual(kpi_com.with_user(cons_user).name, "KPI Comercial")
            kpi_com.with_user(cons_user).message_post(body="Parecer do Conselho")
            with self.assertRaises(AccessError):
                kpi_com.with_user(cons_user).write({"name": "Hacked"})

    def test_08_dashboard_summary_rpc(self):
        obj1 = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "objective",
                "name": "Obj Summary 1",
                "year": 2035,
                "manual_progress": 80.0,
            }
        )
        obj2 = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "objective",
                "name": "Obj Summary 2",
                "year": 2035,
                "manual_progress": 40.0,
            }
        )
        kr = self.Node.with_user(self.user_admin).create(
            {
                "node_type": "key_result",
                "name": "KR Summary",
                "parent_id": obj1.id,
                "manual_progress": 80.0,
                "department_ids": [Command.set([self.dept_comercial.id])],
            }
        )
        summary = self.Node.with_user(self.user_viewer).get_dashboard_summary(
            [("effective_year", "=", 2035)]
        )
        self.assertAlmostEqual(summary["overall_progress"], 60.0, places=1)
        self.assertEqual(summary["counts"]["objectives"], 2)
        self.assertEqual(summary["counts"]["key_results"], 1)
        by_id = {o["id"]: o for o in summary["objectives"]}
        self.assertAlmostEqual(by_id[obj1.id]["progress"], 80.0, places=1)
        self.assertAlmostEqual(by_id[obj2.id]["progress"], 40.0, places=1)
        self.assertEqual(by_id[obj1.id]["kr_count"], 1)
        self.assertEqual(kr.parent_id.id, obj1.id)

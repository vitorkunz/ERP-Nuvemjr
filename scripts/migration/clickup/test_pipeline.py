"""Offline unit tests for ClickUp extractor budget, cache and normalization."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract_clickup  # noqa: E402
import load_clickup_to_odoo  # noqa: E402


class FakeResponse:
    def __init__(self, status_code, payload, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class ClickUpPipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.staging_dir = self.tmpdir.name
        self.old_token = os.environ.get("CLICKUP_API_TOKEN")
        os.environ["CLICKUP_API_TOKEN"] = "pk_test_dummy"

    def tearDown(self):
        if self.old_token is None:
            os.environ.pop("CLICKUP_API_TOKEN", None)
        else:
            os.environ["CLICKUP_API_TOKEN"] = self.old_token
        self.tmpdir.cleanup()

    def _mock_router(self, url, headers=None, params=None, timeout=30):
        if url.endswith("/team"):
            return FakeResponse(
                200,
                {
                    "teams": [
                        {
                            "id": "90171038512",
                            "members": [
                                {
                                    "user": {
                                        "id": 101,
                                        "username": "Ana Comercial",
                                        "email": "ana@nuvemjr.com.br",
                                    },
                                    "role": 2,
                                }
                            ],
                        }
                    ]
                },
            )
        if "/team/90171038512/space" in url:
            return FakeResponse(
                200,
                {
                    "spaces": [
                        {
                            "id": "sp_crm",
                            "name": "Comercial / CRM",
                            "statuses": [{"status": "lead"}, {"status": "proposta enviada"}],
                        },
                        {
                            "id": "sp_proj",
                            "name": "Projetos",
                            "statuses": [{"status": "a fazer"}, {"status": "em andamento"}],
                        },
                    ]
                },
            )
        if "/space/sp_crm/folder" in url:
            return FakeResponse(200, {"folders": []})
        if "/space/sp_crm/list" in url:
            return FakeResponse(200, {"lists": [{"id": "lst_crm_1", "name": "Funil 2026"}]})
        if "/space/sp_proj/folder" in url:
            return FakeResponse(
                200,
                {
                    "folders": [
                        {
                            "id": "fld_p1",
                            "name": "Cliente Alpha - Social Media",
                            "lists": [{"id": "lst_p1_sprint", "name": "Entregas"}],
                        }
                    ]
                },
            )
        if "/space/sp_proj/list" in url:
            return FakeResponse(200, {"lists": []})
        if "/team/90171038512/task" in url:
            param_dict = dict(params or [])
            space_id = param_dict.get("space_ids[]")
            if space_id == "sp_crm":
                return FakeResponse(
                    200,
                    {
                        "last_page": True,
                        "tasks": [
                            {
                                "id": "cu_lead_1",
                                "name": "Lead Padaria Central",
                                "text_content": "Interesse em gestao de redes sociais",
                                "status": {"status": "proposta enviada", "type": "custom"},
                                "assignees": [{"id": 101, "username": "Ana Comercial", "email": "ana@nuvemjr.com.br"}],
                                "tags": [{"name": "Gestão de Redes Sociais"}],
                                "space": {"id": "sp_crm"},
                                "folder": {"id": "", "hidden": True},
                                "list": {"id": "lst_crm_1", "name": "Funil 2026"},
                                "custom_fields": [
                                    {"name": "Valor Estimado", "type": "currency", "value": "2500"},
                                    {
                                        "name": "Origem",
                                        "type": "drop_down",
                                        "value": 1,
                                        "type_config": {
                                            "options": [
                                                {"id": "o0", "name": "Instagram", "orderindex": 0},
                                                {"id": "o1", "name": "Indicação", "orderindex": 1},
                                            ]
                                        },
                                    },
                                ],
                            }
                        ],
                    },
                )
            return FakeResponse(
                200,
                {
                    "last_page": True,
                    "tasks": [
                        {
                            "id": "cu_t1",
                            "name": "Onboarding do Cliente",
                            "text_content": "Coletar acessos",
                            "status": {"status": "em andamento", "type": "custom"},
                            "assignees": [{"id": 101, "username": "Ana Comercial", "email": "ana@nuvemjr.com.br"}],
                            "tags": [{"name": "Social Media"}],
                            "due_date": "1767225600000",
                            "time_estimate": 7200000,
                            "space": {"id": "sp_proj"},
                            "folder": {"id": "fld_p1", "name": "Cliente Alpha - Social Media", "hidden": False},
                            "list": {"id": "lst_p1_sprint", "name": "Entregas"},
                            "custom_fields": [],
                        },
                        {
                            "id": "cu_t2",
                            "name": "Subtarefa: Criar Drive",
                            "parent": "cu_t1",
                            "status": {"status": "a fazer", "type": "open"},
                            "assignees": [],
                            "tags": [],
                            "space": {"id": "sp_proj"},
                            "folder": {"id": "fld_p1", "name": "Cliente Alpha - Social Media", "hidden": False},
                            "list": {"id": "lst_p1_sprint", "name": "Entregas"},
                            "custom_fields": [],
                        },
                    ],
                },
            )
        return FakeResponse(404, {"err": f"Unexpected URL {url}"})

    def test_discover_uses_2_calls_then_cache(self):
        with patch("extract_clickup.requests.get", side_effect=self._mock_router) as mock_get:
            extract_clickup.main(["discover", "--staging-dir", self.staging_dir, "--max-calls", "5"])
            self.assertEqual(mock_get.call_count, 2)
            # Second run hits disk cache with 0 API calls
            extract_clickup.main(["discover", "--staging-dir", self.staging_dir, "--max-calls", "5"])
            self.assertEqual(mock_get.call_count, 2)

    def test_budget_limit_blocks_extra_calls(self):
        with patch("extract_clickup.requests.get", side_effect=self._mock_router):
            client = extract_clickup.ClickUpClient("pk_test", self.staging_dir, max_calls=1)
            client.get("/team", "team")
            with self.assertRaises(extract_clickup.BudgetExceededError):
                client.get("/team/90171038512/space", "spaces")

    def test_extract_and_normalize_crm_and_projects(self):
        with patch("extract_clickup.requests.get", side_effect=self._mock_router) as mock_get:
            extract_clickup.main(
                [
                    "extract",
                    "--staging-dir",
                    self.staging_dir,
                    "--crm-space-ids",
                    "sp_crm",
                    "--project-space-ids",
                    "sp_proj",
                    "--max-calls",
                    "20",
                ]
            )
            # 2 (discover) + 4 (folders/lists) + 2 (tasks crm + proj) = 8 calls
            self.assertEqual(mock_get.call_count, 8)

        with open(os.path.join(self.staging_dir, "normalized_crm.json"), "r", encoding="utf-8") as fh:
            crm = json.load(fh)
        self.assertEqual(len(crm["leads"]), 1)
        lead = crm["leads"][0]
        self.assertEqual(lead["custom_fields"]["Valor Estimado"], 2500.0)
        self.assertEqual(lead["custom_fields"]["Origem"], "Indicação")

        with open(os.path.join(self.staging_dir, "normalized_projects.json"), "r", encoding="utf-8") as fh:
            projs = json.load(fh)
        self.assertEqual(len(projs["projects"]), 1)
        tasks = projs["projects"][0]["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]["time_estimate_hours"], 2.0)
        self.assertEqual(tasks[1]["parent_id"], "cu_t1")

        with open(os.path.join(self.staging_dir, "mapping_template.json"), "r", encoding="utf-8") as fh:
            mapping = json.load(fh)
        self.assertEqual(mapping["crm_stage_map"]["proposta enviada"], "Proposta Enviada / Negociação")
        self.assertEqual(mapping["crm_custom_field_map"]["Valor Estimado"], "expected_revenue")
        self.assertEqual(mapping["task_stage_map"]["em andamento"], "Em Execução")
        self.assertTrue(os.path.isfile(os.path.join(self.staging_dir, "extraction_report.md")))

    def test_parse_members_csv_filters_institutional_and_maps_roles(self):
        csv_path = os.path.join(self.staging_dir, "members.csv")
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            fh.write(
                "First Name ,Last Name,Email Address ,Status [READ ONLY],Diretoria,Cargo\n"
                "Administrativo-Financeiro,Nuvem Jr.,adm.fin@nuvemjr.com.br,Active,Adm-fin,Diretoria\n"
                "Contato,Nuvem Jr,contato@nuvemjr.com.br,Active,Presidencia,Institucional\n"
                "Comercial,Nuvem Jr.,comercial@nuvemjr.com.br,Active,Comercial,Institucional\n"
                "Josué,Lima,josue.lima@nuvemjr.com.br,Active,Presidencia,Diretor\n"
                "Vitor,Kunz,vitor.kunz@nuvemjr.com.br,Active,Adm-fin,Diretor\n"
                "Letícia,Puhl,leticia.puhl@nuvemjr.com.br,Active,Comercial,Gerente\n"
                "Vicente,Yamato,vicente.yamato@nuvemjr.com.br,Active,GP,Membro\n"
                "Antigo,Membro,antigo@nuvemjr.com.br,Suspended,GP,Membro\n"
            )
        members, skipped = load_clickup_to_odoo.parse_members_csv(csv_path)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["email"], "comercial@nuvemjr.com.br")
        self.assertEqual(len(members), 6)
        self.assertFalse(members[0]["create_employee"])
        self.assertFalse(members[0]["is_admin"])
        self.assertFalse(members[1]["create_employee"])
        self.assertEqual(members[2]["department_name"], "Presidência")
        self.assertEqual(members[2]["job_name"], "Presidente")
        self.assertTrue(members[2]["is_admin"])
        self.assertEqual(members[3]["department_name"], "Administrativo-Financeiro")
        self.assertEqual(members[3]["job_name"], "Diretor")
        self.assertTrue(members[3]["is_admin"])
        self.assertTrue(members[3]["create_employee"])
        self.assertEqual(members[4]["department_name"], "Comercial")
        self.assertEqual(members[4]["job_name"], "Gerente")
        self.assertFalse(members[4]["is_admin"])
        self.assertEqual(members[5]["department_name"], "Gestão de Pessoas")
        self.assertEqual(members[5]["job_name"], "Assessor")

        grp_ids = {
            "base.group_user": 1,
            "base.group_system": 5,
            "base.group_erp_manager": 3,
            "project.group_project_user": 30,
            "project.group_project_manager": 31,
            "sales_team.group_sale_salesman_all_leads": 20,
            "sales_team.group_sale_manager": 21,
            "hr_timesheet.group_hr_timesheet_user": 74,
            "hr_timesheet.group_hr_timesheet_approver": 75,
            "hr_timesheet.group_timesheet_manager": 76,
            "hr.group_hr_user": 26,
            "hr.group_hr_manager": 27,
            "account.group_account_readonly": 47,
            "account.group_account_invoice": 48,
            "account.group_account_basic": 49,
            "account.group_account_user": 50,
            "account.group_account_manager": 51,
            "hr_recruitment.group_hr_recruitment_user": 39,
            "hr_recruitment.group_hr_recruitment_manager": 40,
            "website.group_website_restricted_editor": 67,
            "website.group_website_designer": 68,
            "event.group_event_user": 65,
            "event.group_event_manager": 66,
            "mass_mailing.group_mass_mailing_user": 28,
            "mass_mailing.group_mass_mailing_campaign": 29,
            "survey.group_survey_user": 36,
            "survey.group_survey_manager": 37,
            "hr_holidays.group_hr_holidays_user": 79,
            "hr_holidays.group_hr_holidays_manager": 80,
            "hr_expense.group_hr_expense_user": 72,
            "hr_expense.group_hr_expense_manager": 73,
            "nuvemjr_marketing_agency.group_menu_sales": 90,
        }
        # Adm-fin institutional user: Bookkeeper + Expenses, no Timesheets, no Sales menu, no admin
        adm_cmds = load_clickup_to_odoo._build_member_group_commands(members[0], grp_ids)
        self.assertIn((4, 50), adm_cmds)
        self.assertIn((4, 72), adm_cmds)
        self.assertIn((3, 74), adm_cmds)
        self.assertIn((3, 90), adm_cmds)
        self.assertIn((3, 5), adm_cmds)
        # Presidente gets full admin groups
        pres_cmds = load_clickup_to_odoo._build_member_group_commands(members[2], grp_ids)
        self.assertIn((4, 5), pres_cmds)
        self.assertIn((4, 51), pres_cmds)
        self.assertIn((4, 90), pres_cmds)
        # Comercial: Sales menu + readonly invoicing, no Timesheets, no admin
        com_cmds = load_clickup_to_odoo._build_member_group_commands(members[4], grp_ids)
        self.assertIn((4, 90), com_cmds)
        self.assertIn((4, 47), com_cmds)
        self.assertIn((3, 74), com_cmds)
        self.assertIn((3, 5), com_cmds)
        # GP: Recruitment + Restricted Website + Events + Timesheets + Time Off + Expenses + HR
        gp_cmds = load_clickup_to_odoo._build_member_group_commands(members[5], grp_ids)
        self.assertIn((4, 39), gp_cmds)
        self.assertIn((4, 67), gp_cmds)
        self.assertIn((4, 65), gp_cmds)
        self.assertIn((4, 75), gp_cmds)
        self.assertIn((4, 79), gp_cmds)
        self.assertIn((4, 72), gp_cmds)
        self.assertIn((4, 26), gp_cmds)
        self.assertIn((3, 90), gp_cmds)
        # Marketing: Designer Website + Events + Email Marketing + Surveys, no Timesheets/Sales/Holidays/Expenses
        mkt_member = {"department_name": "Marketing", "job_name": "Assessor", "email": "m@nuvemjr.com.br", "is_admin": False}
        mkt_cmds = load_clickup_to_odoo._build_member_group_commands(mkt_member, grp_ids)
        self.assertIn((4, 68), mkt_cmds)
        self.assertIn((4, 65), mkt_cmds)
        self.assertIn((4, 28), mkt_cmds)
        self.assertIn((4, 29), mkt_cmds)
        self.assertIn((4, 36), mkt_cmds)
        self.assertIn((3, 74), mkt_cmds)
        self.assertIn((3, 90), mkt_cmds)
        # Projetos: Project Manager + Surveys + Sales menu, no Timesheets
        proj_member = {"department_name": "Projetos", "job_name": "Assessor", "email": "p@nuvemjr.com.br", "is_admin": False}
        proj_cmds = load_clickup_to_odoo._build_member_group_commands(proj_member, grp_ids)
        self.assertIn((4, 31), proj_cmds)
        self.assertIn((4, 36), proj_cmds)
        self.assertIn((4, 90), proj_cmds)
        self.assertIn((3, 74), proj_cmds)


if __name__ == "__main__":
    unittest.main(verbosity=2)

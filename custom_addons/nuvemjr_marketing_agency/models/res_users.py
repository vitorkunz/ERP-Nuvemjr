from odoo import Command, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    sidebar_type = fields.Selection(
        selection=[
            ("invisible", "Oculta"),
            ("small", "Compacta"),
            ("large", "Grande"),
        ],
        string="Barra Lateral",
        default="invisible",
    )
    chatter_position = fields.Selection(
        selection=[
            ("side", "Lateral"),
            ("bottom", "Inferior"),
        ],
        string="Posição do Chatter",
    )
    dialog_size = fields.Selection(
        selection=[
            ("minimize", "Normal"),
            ("maximize", "Maximizado"),
        ],
        string="Tamanho das Janelas",
    )

    is_nuvemjr_conselheiro = fields.Boolean(
        string="Conselheiro Nuvem Jr.",
        compute="_compute_is_nuvemjr_conselheiro",
    )

    def _compute_is_nuvemjr_conselheiro(self):
        """Identifica usuários ativos na role Conselheiro sem privilégio de Admin do Sistema."""
        conselheiro_group = self.env.ref(
            "nuvemjr_marketing_agency.group_nuvemjr_conselheiro",
            raise_if_not_found=False,
        )
        system_group = self.env.ref("base.group_system", raise_if_not_found=False)
        for user in self:
            if not conselheiro_group or user._is_superuser():
                user.is_nuvemjr_conselheiro = False
                continue
            group_ids = set(user._get_group_ids())
            is_system = bool(system_group and system_group.id in group_ids)
            user.is_nuvemjr_conselheiro = (conselheiro_group.id in group_ids) and not is_system

    def action_apply_nuvemjr_alumni_role(self):
        """Limpa todas as roles anteriores e aplica exclusivamente a role Alumni (Portal)."""
        role_alumni = self.env.ref("nuvemjr_marketing_agency.role_nuvemjr_alumni")
        for user in self.sudo():
            user.with_context(skip_nuvemjr_privilege_check=True).write(
                {
                    "active": True,
                    "notification_type": "email",
                    "role_line_ids": [
                        Command.clear(),
                        Command.create({"role_id": role_alumni.id, "is_hr_managed": True}),
                    ],
                }
            )
            user.set_groups_from_roles(force=True)

    def action_apply_nuvemjr_conselheiro_role(self):
        """Limpa todas as roles anteriores e aplica exclusivamente a role Conselheiro."""
        role_conselheiro = self.env.ref("nuvemjr_marketing_agency.role_nuvemjr_conselheiro")
        for user in self.sudo():
            user.with_context(skip_nuvemjr_privilege_check=True).write(
                {
                    "active": True,
                    "role_line_ids": [
                        Command.clear(),
                        Command.create({"role_id": role_conselheiro.id, "is_hr_managed": True}),
                    ],
                }
            )
            user.set_groups_from_roles(force=True)

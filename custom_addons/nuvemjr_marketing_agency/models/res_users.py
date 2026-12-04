from odoo import Command, api, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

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
        """Converte o usuário para Portal com a role Alumni, preservando o login atual."""
        portal_group = self.env.ref("base.group_portal")
        alumni_group = self.env.ref("nuvemjr_marketing_agency.group_nuvemjr_alumni")
        target_group_ids = [portal_group.id, alumni_group.id]
        for user in self.sudo():
            user.write(
                {
                    "active": True,
                    "notification_type": "email",
                    "group_ids": [Command.set(target_group_ids)],
                }
            )

    def action_apply_nuvemjr_conselheiro_role(self):
        """Aplica exclusivamente a role Conselheiro (somente leitura), limpando grupos de escrita."""
        conselheiro_group = self.env.ref("nuvemjr_marketing_agency.group_nuvemjr_conselheiro")
        for user in self.sudo():
            user.write(
                {
                    "active": True,
                    "group_ids": [Command.set([conselheiro_group.id])],
                }
            )

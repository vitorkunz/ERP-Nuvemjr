from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _get_light_group_xmlids(self):
        """Mantém o grupo Alumni fora de base.group_user_regular (Portal puro)."""
        xmlids = super()._get_light_group_xmlids()
        if "nuvemjr_marketing_agency.group_nuvemjr_alumni" in xmlids:
            return xmlids
        return (*xmlids, "nuvemjr_marketing_agency.group_nuvemjr_alumni")


class ResUsersRoleLine(models.Model):
    _inherit = "res.users.role.line"

    is_hr_managed = fields.Boolean(
        string="Gerenciada pelo RH",
        default=False,
        help="Indica que esta role é mantida automaticamente pelo Departamento/Cargo do funcionário no RH.",
    )

    def _check_direct_role_line_privilege(self, roles):
        """Impede que Adm-Fin (sem base.group_system) conceda/remova Diretoria Executiva via linhas de role."""
        if self.env.su or self.env.context.get("skip_nuvemjr_privilege_check"):
            return
        system_grp = self.env.ref("base.group_system", raise_if_not_found=False)
        if not system_grp:
            return
        for role in roles:
            if system_grp in role.sudo().all_implied_ids and not self.env.user.has_group("base.group_system"):
                raise AccessError(
                    self.env._(
                        "Apenas Diretores ou Administradores do Sistema podem atribuir ou remover a role '%s'.",
                        role.name,
                    )
                )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and not self.env.context.get("skip_nuvemjr_privilege_check"):
            role_ids = [vals.get("role_id") for vals in vals_list if vals.get("role_id")]
            if role_ids:
                self._check_direct_role_line_privilege(self.env["res.users.role"].browse(role_ids))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and not self.env.context.get("skip_nuvemjr_privilege_check"):
            roles_to_check = self.mapped("role_id")
            if vals.get("role_id"):
                roles_to_check |= self.env["res.users.role"].browse(vals["role_id"])
            self._check_direct_role_line_privilege(roles_to_check)
        return super().write(vals)

    def unlink(self):
        if not self.env.su and not self.env.context.get("skip_nuvemjr_privilege_check"):
            self._check_direct_role_line_privilege(self.mapped("role_id"))
        return super().unlink()


class HrDepartment(models.Model):
    _inherit = "hr.department"

    nuvemjr_role_id = fields.Many2one(
        comodel_name="res.users.role",
        string="Role de Acesso Automático",
        ondelete="set null",
        help="Role aplicada automaticamente aos membros vinculados a este departamento.",
    )


class HrJob(models.Model):
    _inherit = "hr.job"

    nuvemjr_role_id = fields.Many2one(
        comodel_name="res.users.role",
        string="Role de Acesso Automático",
        ondelete="set null",
        help="Role aplicada automaticamente aos membros com este cargo.",
    )
    nuvemjr_role_exclusive = fields.Boolean(
        string="Role Exclusiva do Cargo",
        default=False,
        help="Quando marcado, a role deste cargo substitui a role do departamento (ex.: Diretor, Presidente, Trainee, Conselheiro, Alumni).",
    )


class HrVersion(models.Model):
    _inherit = "hr.version"

    @api.model_create_multi
    def create(self, vals_list):
        versions = super().create(vals_list)
        if not self.env.context.get("skip_nuvemjr_role_sync"):
            employees = versions.filtered(
                lambda v: v.employee_id
                and v.employee_id.active
                and v.employee_id.user_id
                and v == v.employee_id.sudo().current_version_id
            ).mapped("employee_id")
            if employees:
                employees.action_sync_nuvemjr_roles()
        return versions

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get("skip_nuvemjr_role_sync") and (
            "department_id" in vals or "job_id" in vals
        ):
            employees = self.filtered(
                lambda v: v.employee_id
                and v.employee_id.active
                and v.employee_id.user_id
                and v == v.employee_id.sudo().current_version_id
            ).mapped("employee_id")
            if employees:
                employees.action_sync_nuvemjr_roles()
        return res


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    def _compute_nuvemjr_target_roles(self):
        """Resolve a(s) role(s) alvo a partir do Cargo e Departamento vigentes."""
        self.ensure_one()
        version = self.sudo().current_version_id or self.sudo().version_id
        if not version:
            return self.env["res.users.role"]
        job = version.job_id
        dept = version.department_id
        if job and job.nuvemjr_role_exclusive and job.nuvemjr_role_id:
            return job.nuvemjr_role_id
        roles = self.env["res.users.role"]
        if dept and dept.nuvemjr_role_id:
            roles |= dept.nuvemjr_role_id
        if job and job.nuvemjr_role_id:
            roles |= job.nuvemjr_role_id
        return roles

    def _check_nuvemjr_role_privilege_guard(self, old_roles, new_roles, target_user=None):
        """Bloqueia escalada/revogação de privilégios administrativos por quem não tem permissão."""
        if self.env.su or self.env.context.get("skip_nuvemjr_privilege_check"):
            return

        system_grp = self.env.ref("base.group_system", raise_if_not_found=False)
        erp_mgr_grp = self.env.ref("base.group_erp_manager", raise_if_not_found=False)
        changed_roles = (new_roles - old_roles) | (old_roles - new_roles)

        touches_system = bool(
            system_grp and any(system_grp in r.sudo().all_implied_ids for r in changed_roles)
        )
        if not touches_system and target_user and system_grp:
            new_has_sys = any(system_grp in r.sudo().all_implied_ids for r in new_roles)
            if system_grp in target_user.sudo().all_group_ids and not new_has_sys:
                touches_system = True

        if touches_system and not self.env.user.has_group("base.group_system"):
            raise AccessError(
                self.env._(
                    "Apenas Diretores ou Administradores do Sistema podem conceder ou revogar "
                    "a role de Diretoria Executiva / acesso de Administrador."
                )
            )

        touches_erp_mgr = bool(
            erp_mgr_grp
            and any(
                (erp_mgr_grp in r.sudo().all_implied_ids)
                and not (system_grp and system_grp in r.sudo().all_implied_ids)
                for r in changed_roles
            )
        )
        if not touches_erp_mgr and target_user and erp_mgr_grp:
            user_groups = target_user.sudo().all_group_ids
            new_has_erp = any(erp_mgr_grp in r.sudo().all_implied_ids for r in new_roles)
            if (
                erp_mgr_grp in user_groups
                and not (system_grp and system_grp in user_groups)
                and not new_has_erp
            ):
                touches_erp_mgr = True

        if touches_erp_mgr and not (
            self.env.user.has_group("base.group_erp_manager")
            or self.env.user.has_group("base.group_system")
        ):
            raise AccessError(
                self.env._(
                    "Apenas Administrativo-Financeiro, Diretores ou Administradores podem "
                    "conceder ou revogar a role de Administrativo-Financeiro."
                )
            )

    def action_sync_nuvemjr_roles(self, replace_all=False):
        """Sincroniza as roles do usuário vinculado conforme Departamento/Cargo no RH."""
        if self.env.context.get("skip_nuvemjr_role_sync"):
            return True

        for employee in self:
            if not employee.user_id:
                continue
            if not employee.active and not replace_all:
                continue

            target_roles = employee._compute_nuvemjr_target_roles()
            if not target_roles and not replace_all:
                continue

            user = employee.user_id.sudo()
            existing_lines = user.role_line_ids
            old_hr_roles = (
                existing_lines.mapped("role_id")
                if replace_all
                else existing_lines.filtered("is_hr_managed").mapped("role_id")
            )

            employee._check_nuvemjr_role_privilege_guard(
                old_hr_roles, target_roles, target_user=user
            )

            if replace_all:
                lines_to_remove = existing_lines.filtered(lambda l: l.role_id not in target_roles)
            else:
                lines_to_remove = existing_lines.filtered(
                    lambda l: l.is_hr_managed and l.role_id not in target_roles
                )

            commands = [Command.unlink(line.id) for line in lines_to_remove]
            for role in target_roles:
                existing_line = existing_lines.filtered(lambda l: l.role_id == role)[:1]
                if existing_line:
                    if not existing_line.is_hr_managed:
                        commands.append(Command.update(existing_line.id, {"is_hr_managed": True}))
                else:
                    commands.append(
                        Command.create(
                            {
                                "role_id": role.id,
                                "is_hr_managed": True,
                            }
                        )
                    )

            write_vals = {}
            if commands:
                write_vals["role_line_ids"] = commands
            if any(r.share for r in target_roles) and user.notification_type != "email":
                write_vals["notification_type"] = "email"

            if write_vals:
                user.with_context(skip_nuvemjr_privilege_check=True).write(write_vals)
            user.set_groups_from_roles(force=True)

            if old_hr_roles != target_roles:
                old_names = ", ".join(old_hr_roles.mapped("name")) or "Nenhuma"
                new_names = ", ".join(target_roles.mapped("name")) or "Nenhuma"
                body = Markup(
                    "<p><strong>Roles sincronizadas pelo RH:</strong> %(old)s &rarr; %(new)s</p>"
                ) % {"old": old_names, "new": new_names}
                employee.sudo().message_post(body=body, subtype_xmlid="mail.mt_note")
        return True

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        if not self.env.context.get("skip_nuvemjr_role_sync"):
            to_sync = employees.filtered(lambda e: e.active and e.user_id)
            if to_sync:
                to_sync.action_sync_nuvemjr_roles()
        return employees

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get("skip_nuvemjr_role_sync") and "user_id" in vals:
            to_sync = self.filtered(lambda e: e.active and e.user_id)
            if to_sync:
                to_sync.action_sync_nuvemjr_roles()
        return res

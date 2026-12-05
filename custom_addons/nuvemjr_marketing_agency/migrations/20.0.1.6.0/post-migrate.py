from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    ensure_nuvemjr_roles_and_mappings,
    ensure_test_role_users,
    migrate_existing_members_to_roles,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_nuvemjr_roles_and_mappings(env)
    migrate_existing_members_to_roles(env)
    ensure_test_role_users(env)

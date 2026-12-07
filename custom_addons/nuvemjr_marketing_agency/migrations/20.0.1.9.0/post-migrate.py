from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    ensure_nuvemjr_roles_and_mappings,
    ensure_test_role_users,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_nuvemjr_roles_and_mappings(env)
    ensure_test_role_users(env)

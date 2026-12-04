from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    _grant_conselheiro_submenus,
    ensure_offboarding_master_data,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_offboarding_master_data(env)
    _grant_conselheiro_submenus(env)

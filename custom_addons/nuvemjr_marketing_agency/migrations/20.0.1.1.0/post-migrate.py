from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import apply_nuvemjr_branding_and_icons


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    apply_nuvemjr_branding_and_icons(env)

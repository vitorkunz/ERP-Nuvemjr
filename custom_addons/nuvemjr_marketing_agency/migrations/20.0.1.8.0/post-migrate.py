from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import _set_default_sidebar_invisible


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _set_default_sidebar_invisible(env)

from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import _configure_app_menu_order


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _configure_app_menu_order(env)

from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    _repair_app_menu_icons,
    ensure_subscription_and_appraisal_setup,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_subscription_and_appraisal_setup(env)
    _repair_app_menu_icons(env)

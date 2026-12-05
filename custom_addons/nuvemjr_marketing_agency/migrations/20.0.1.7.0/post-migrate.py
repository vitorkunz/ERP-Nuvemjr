from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    _repair_app_menu_icons,
    apply_nuvemjr_brazilian_localization,
    deduplicate_brazilian_cities,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    deduplicate_brazilian_cities(env)
    apply_nuvemjr_brazilian_localization(env)
    _repair_app_menu_icons(env)

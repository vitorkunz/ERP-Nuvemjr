from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    _configure_app_menu_order,
    _grant_conselheiro_submenus,
    _repair_app_menu_icons,
    apply_nuvemjr_brazilian_localization,
    deduplicate_brazilian_cities,
    ensure_fiscal_role_groups,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    deduplicate_brazilian_cities(env)
    apply_nuvemjr_brazilian_localization(env)
    ensure_fiscal_role_groups(env)
    _configure_app_menu_order(env)
    _grant_conselheiro_submenus(env)
    _repair_app_menu_icons(env)

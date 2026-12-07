from odoo import SUPERUSER_ID, api

from odoo.addons.nuvemjr_marketing_agency.hooks import (
    _configure_app_menu_order,
    _grant_conselheiro_submenus,
    _repair_app_menu_icons,
    ensure_horizonte_department_metadata,
    ensure_nuvemjr_roles_and_mappings,
    ensure_subscription_and_appraisal_setup,
    ensure_test_role_users,
    migrate_existing_members_to_roles,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_subscription_and_appraisal_setup(env)
    ensure_nuvemjr_roles_and_mappings(env)
    ensure_horizonte_department_metadata(env)
    _configure_app_menu_order(env)
    _grant_conselheiro_submenus(env)
    migrate_existing_members_to_roles(env)
    ensure_test_role_users(env)
    _repair_app_menu_icons(env)

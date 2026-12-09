from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    obsolete_xmlids = [
        "nuvemjr_horizonte.view_department_form_horizonte",
        "nuvemjr_horizonte.menu_horizonte_strategy_board",
        "nuvemjr_horizonte.menu_horizonte_executive",
        "nuvemjr_horizonte.menu_horizonte_at_risk",
        "nuvemjr_horizonte.menu_horizonte_all_nodes",
        "nuvemjr_horizonte.action_horizonte_strategy_board",
        "nuvemjr_horizonte.action_horizonte_at_risk",
        "nuvemjr_horizonte.view_horizonte_at_risk_list",
    ]
    for xmlid in obsolete_xmlids:
        rec = env.ref(xmlid, raise_if_not_found=False)
        if rec:
            rec.sudo().unlink()

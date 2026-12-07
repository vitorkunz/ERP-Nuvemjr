{
    "name": "Horizonte OKRs",
    "summary": (
        "Plataforma de planejamento estratégico, identidade organizacional (Eras, Missão e Valores), "
        "OKRs em cascata, KPIs com check-ins e sincronização opcional via consultas Odoo."
    ),
    "version": "20.0.1.0.0",
    "category": "Productivity/Strategy",
    "author": "Nuvem Jr.",
    "license": "LGPL-3",
    "depends": [
        "base",
        "mail",
        "hr",
        "web",
    ],
    "data": [
        "security/horizonte_security.xml",
        "security/ir.access.csv",
        "data/horizonte_cycle_data.xml",
        "data/horizonte_cron_data.xml",
        "wizard/horizonte_checkin_wizard_views.xml",
        "wizard/horizonte_snapshot_wizard_views.xml",
        "views/horizonte_cycle_views.xml",
        "views/horizonte_identity_views.xml",
        "views/horizonte_node_views.xml",
        "views/hr_department_views.xml",
        "views/horizonte_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "nuvemjr_horizonte/static/src/lib/dossier_theme.js",
            "nuvemjr_horizonte/static/src/strategy_board/strategy_board_action.scss",
            "nuvemjr_horizonte/static/src/strategy_board/strategy_board_action.js",
            "nuvemjr_horizonte/static/src/strategy_board/strategy_board_action.xml",
            "nuvemjr_horizonte/static/src/widgets/kpi_sparkline/kpi_sparkline.scss",
            "nuvemjr_horizonte/static/src/widgets/kpi_sparkline/kpi_sparkline.js",
            "nuvemjr_horizonte/static/src/widgets/kpi_sparkline/kpi_sparkline.xml",
        ],
    },
    "installable": True,
    "application": True,
    "auto_install": False,
}

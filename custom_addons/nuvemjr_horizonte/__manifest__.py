{
    "name": "Horizonte OKRs",
    "summary": (
        "Plataforma nativa Odoo para planejamento estratégico, identidade organizacional "
        "(Eras, Missão e Valores), OKRs em cascata e KPIs com check-ins diretos."
    ),
    "version": "20.0.1.1.0",
    "category": "Productivity/Strategy",
    "author": "Nuvem Jr.",
    "license": "LGPL-3",
    "depends": [
        "base",
        "mail",
        "hr",
        "web",
        "web_hierarchy",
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
        "views/horizonte_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "nuvemjr_horizonte/static/src/components/horizonte_dashboard.scss",
            "nuvemjr_horizonte/static/src/components/horizonte_dashboard.js",
            "nuvemjr_horizonte/static/src/components/horizonte_dashboard.xml",
            "nuvemjr_horizonte/static/src/views/horizonte_views.js",
            "nuvemjr_horizonte/static/src/views/horizonte_views.xml",
        ],
        "web.assets_backend_lazy": [
            "nuvemjr_horizonte/static/src/views/horizonte_hierarchy_view.js",
            "nuvemjr_horizonte/static/src/views/horizonte_hierarchy_view.xml",
        ],
    },
    "installable": True,
    "application": True,
    "auto_install": False,
}

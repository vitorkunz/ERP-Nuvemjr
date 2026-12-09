/** @odoo-module **/

import { registry } from "@web/core/registry";
import { kanbanView } from "@web/views/kanban/kanban_view";
import { KanbanRenderer } from "@web/views/kanban/kanban_renderer";
import { listView } from "@web/views/list/list_view";
import { ListRenderer } from "@web/views/list/list_renderer";
import { HorizonteDashboard } from "../components/horizonte_dashboard";

export class HorizonteKanbanRenderer extends KanbanRenderer {
    static template = "nuvemjr_horizonte.DashboardKanbanRenderer";
    static components = {
        ...KanbanRenderer.components,
        HorizonteDashboard,
    };
}

export class HorizonteListRenderer extends ListRenderer {
    static template = "nuvemjr_horizonte.DashboardListRenderer";
    static components = {
        ...ListRenderer.components,
        HorizonteDashboard,
    };
}

registry.category("views").add("horizonte_dashboard_kanban", {
    ...kanbanView,
    Renderer: HorizonteKanbanRenderer,
});

registry.category("views").add("horizonte_dashboard_list", {
    ...listView,
    Renderer: HorizonteListRenderer,
});

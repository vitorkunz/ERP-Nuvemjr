/** @odoo-module **/

import { registry } from "@web/core/registry";
import { hierarchyView } from "@web_hierarchy/hierarchy_view";
import { HierarchyRenderer } from "@web_hierarchy/hierarchy_renderer";
import { HorizonteDashboard } from "../components/horizonte_dashboard";

export class HorizonteHierarchyRenderer extends HierarchyRenderer {
    static template = "nuvemjr_horizonte.DashboardHierarchyRenderer";
    static components = {
        ...HierarchyRenderer.components,
        HorizonteDashboard,
    };
}

registry.category("views").add("horizonte_dashboard_hierarchy", {
    ...hierarchyView,
    Renderer: HorizonteHierarchyRenderer,
});

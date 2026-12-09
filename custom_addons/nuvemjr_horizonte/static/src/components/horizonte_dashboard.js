/** @odoo-module **/

import { Component, onWillStart, proxy } from "@odoo/owl";
import { useBus, useService } from "@web/core/utils/hooks";

export class HorizonteDashboard extends Component {
    static template = "nuvemjr_horizonte.HorizonteDashboard";

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = proxy({ summary: null });

        if (this.env.searchModel) {
            useBus(this.env.searchModel, "update", () => this.fetchSummary());
        }
        onWillStart(() => this.fetchSummary());
    }

    async fetchSummary() {
        const domain = this.env.searchModel?.domain ?? [];
        this.state.summary = await this.orm.call(
            "horizonte.node",
            "get_dashboard_summary",
            [domain]
        );
    }

    openObjective(objId) {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "horizonte.node",
            res_id: objId,
            views: [[false, "form"]],
        });
    }

    toggleAtRiskFilter() {
        const searchModel = this.env.searchModel;
        if (!searchModel) return;
        const item = Object.values(searchModel.searchItems).find(
            (si) => si.name === "at_risk"
        );
        if (item) {
            searchModel.toggleSearchItem(item.id);
        }
    }
}

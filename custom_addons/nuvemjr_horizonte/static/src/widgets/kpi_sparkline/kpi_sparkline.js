/** @odoo-module **/

import { Component, computed, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

export class KpiSparklineWidget extends Component {
    static template = "nuvemjr_horizonte.KpiSparklineWidget";
    props = useProps({ ...standardWidgetProps });

    chart = computed(() => {
        const raw = this.props.record?.data?.sparkline_json;
        if (!raw) return null;
        let parsed;
        try {
            parsed = JSON.parse(raw);
        } catch {
            return null;
        }
        const baseline = Number(parsed.baseline ?? 0);
        const target = Number(parsed.target ?? 100);
        const current = Number(parsed.current ?? baseline);
        const pts = parsed.points || [];

        const series = pts.length > 0 ? [baseline, ...pts.map((p) => Number(p.value))] : [baseline, current];
        const allVals = [...series, baseline, target];
        let minV = Math.min(...allVals);
        let maxV = Math.max(...allVals);
        if (minV === maxV) {
            minV -= 1;
            maxV += 1;
        }

        const w = 280;
        const h = 76;
        const padX = 8;
        const padY = 10;
        const toX = (idx, count) =>
            count <= 1 ? padX : padX + (idx / (count - 1)) * (w - padX * 2);
        const toY = (val) =>
            padY + (1 - (val - minV) / (maxV - minV)) * (h - padY * 2);

        const coords = series.map((v, i) => ({
            x: Math.round(toX(i, series.length) * 10) / 10,
            y: Math.round(toY(v) * 10) / 10,
            val: v,
            label: i === 0 ? "Base" : pts[i - 1]?.date || "Atual",
        }));

        return {
            width: w,
            height: h,
            polyline: coords.map((c) => `${c.x},${c.y}`).join(" "),
            coords,
            targetY: Math.round(toY(target) * 10) / 10,
            baseline,
            target,
            current,
            unit: parsed.unit || "",
            count: pts.length,
        };
    });
}

registry.category("view_widgets").add("horizonte_kpi_sparkline", {
    component: KpiSparklineWidget,
    fieldDependencies: [{ name: "sparkline_json", type: "text" }],
});

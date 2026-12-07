/** @odoo-module **/

import {
    Component,
    onMounted,
    onPatched,
    onWillStart,
    onWillUnmount,
    proxy,
    signal,
    useProps,
} from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { FormViewDialog } from "@web/views/view_dialogs/form_view_dialog";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import {
    filterStrategyNodes,
    filterVisibleIds,
    formatMetricValue,
    getActiveEraForYears,
    getDossierTheme,
    getInitials,
} from "../lib/dossier_theme";

const STATUS_META = {
    not_started: { label: "Não Iniciado", cls: "hz_status_neutral" },
    on_track: { label: "No Ritmo", cls: "hz_status_success" },
    at_risk: { label: "Em Risco", cls: "hz_status_warning" },
    off_track: { label: "Fora do Ritmo", cls: "hz_status_danger" },
    done: { label: "Concluído", cls: "hz_status_done" },
};

export class StrategyBoardAction extends Component {
    static template = "nuvemjr_horizonte.StrategyBoardAction";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.actionService = useService("action");
        this.notification = useService("notification");

        this.boardRef = signal.ref();
        this._resizeObserver = null;

        const params = this.props.action?.params || {};
        const initialYear = params.year ? [Number(params.year)] : [];
        const initialLens = params.lens_value_id ? Number(params.lens_value_id) : null;

        this.state = proxy({
            loading: true,
            data: null,
            viewMode: "cascade",
            selectedYears: initialYear,
            selectedSemesters: [],
            strictMode: false,
            teamFilter: "all",
            userFilter: "all",
            lensValueId: initialLens,
            searchQuery: "",
            expandedObjIds: [],
            expandedKrIds: [],
            connectors: [],
            syncingNodeId: null,
        });

        onWillStart(async () => {
            await this.loadData(true);
        });

        onMounted(() => {
            this._setupResizeObserver();
            this._recomputeConnectors();
        });

        onPatched(() => {
            this._recomputeConnectors();
        });

        onWillUnmount(() => {
            if (this._resizeObserver) {
                this._resizeObserver.disconnect();
                this._resizeObserver = null;
            }
        });
    }

    async loadData(initial = false) {
        this.state.loading = true;
        try {
            const payload = await this.orm.call(
                "horizonte.node",
                "get_strategy_board_data",
                []
            );
            this.state.data = payload;

            if (initial) {
                if (this.state.selectedYears.length === 0) {
                    const objYears = payload.nodes
                        .filter((n) => n.node_type === "objective" && n.year)
                        .map((n) => n.year);
                    const currentYear = new Date().getFullYear();
                    if (objYears.includes(currentYear)) {
                        this.state.selectedYears = [currentYear];
                    } else if (objYears.length > 0) {
                        this.state.selectedYears = [Math.max(...objYears)];
                    } else {
                        this.state.selectedYears = [currentYear];
                    }
                }
                this._autoExpandFirst();
            }
        } finally {
            this.state.loading = false;
        }
    }

    _autoExpandFirst() {
        const objectives = this.getVisibleObjectives();
        if (objectives.length > 0) {
            const firstObj = objectives[0];
            if (!this.state.expandedObjIds.includes(firstObj.id)) {
                this.state.expandedObjIds = [firstObj.id];
            }
            const firstKrs = (this.getChildrenMap().get(firstObj.id) || []).filter(
                (c) => c.node_type === "key_result"
            );
            if (firstKrs.length > 0 && !this.state.expandedKrIds.includes(firstKrs[0].id)) {
                this.state.expandedKrIds = [firstKrs[0].id];
            }
        }
    }

    _setupResizeObserver() {
        const el = this.boardRef();
        if (!el || typeof ResizeObserver === "undefined") return;
        this._resizeObserver = new ResizeObserver(() => this._recomputeConnectors());
        this._resizeObserver.observe(el);
    }

    // ── Computed Helpers ────────────────────────────────────────────────
    getNodesById() {
        const map = new Map();
        for (const n of this.state.data?.nodes || []) {
            map.set(n.id, n);
        }
        return map;
    }

    getChildrenMap() {
        const map = new Map();
        for (const n of this.state.data?.nodes || []) {
            if (n.parent_id) {
                if (!map.has(n.parent_id)) map.set(n.parent_id, []);
                map.get(n.parent_id).push(n);
            }
        }
        return map;
    }

    getCyclesById() {
        const map = new Map();
        for (const c of this.state.data?.cycles || []) {
            map.set(c.id, c);
        }
        return map;
    }

    getDepartmentsById() {
        const map = new Map();
        for (const d of this.state.data?.departments || []) {
            map.set(d.id, d);
        }
        return map;
    }

    getUsersById() {
        const map = new Map();
        for (const u of this.state.data?.users || []) {
            map.set(u.id, u);
        }
        return map;
    }

    getValuesById() {
        const map = new Map();
        for (const v of this.state.data?.values || []) {
            map.set(v.id, v);
        }
        return map;
    }

    getAvailableYears() {
        const yrs = new Set([2024, 2025, 2026, 2027]);
        for (const c of this.state.data?.cycles || []) {
            if (c.year) yrs.add(c.year);
        }
        for (const n of this.state.data?.nodes || []) {
            if (n.year) yrs.add(n.year);
        }
        return Array.from(yrs).sort((a, b) => a - b);
    }

    getActiveEra() {
        return getActiveEraForYears(
            this.state.data?.eras || [],
            this.state.selectedYears
        );
    }

    getActiveValues() {
        const values = this.state.data?.values || [];
        const years = this.state.selectedYears;
        if (!years || years.length === 0) return values;
        return values.filter((v) =>
            years.some(
                (y) =>
                    (!v.start_year || v.start_year <= y) &&
                    (!v.end_year || v.end_year >= y)
            )
        );
    }

    getVisibleIdSet() {
        const nodes = this.state.data?.nodes || [];
        const byId = this.getNodesById();
        const childrenMap = this.getChildrenMap();
        const cyclesById = this.getCyclesById();
        const baseVisible = filterVisibleIds(nodes, cyclesById, {
            years: this.state.selectedYears,
            semesters: this.state.selectedSemesters,
            strict: this.state.strictMode,
        });
        return filterStrategyNodes(nodes, byId, childrenMap, baseVisible, {
            searchQuery: this.state.searchQuery,
            teamFilter: this.state.teamFilter,
            userFilter: this.state.userFilter,
        });
    }

    getVisibleObjectives() {
        const visible = this.getVisibleIdSet();
        return (this.state.data?.nodes || []).filter(
            (n) => n.node_type === "objective" && visible.has(n.id)
        );
    }

    getVisibleKrs() {
        const visible = this.getVisibleIdSet();
        const childrenMap = this.getChildrenMap();
        const objectives = this.getVisibleObjectives();
        const result = [];
        objectives.forEach((obj, objIdx) => {
            if (!this.state.expandedObjIds.includes(obj.id)) return;
            const krs = (childrenMap.get(obj.id) || []).filter(
                (c) => c.node_type === "key_result" && visible.has(c.id)
            );
            krs.forEach((kr, krIdx) => {
                result.push({
                    node: kr,
                    code: `O${objIdx + 1}.KR${krIdx + 1}`,
                    parentId: obj.id,
                });
            });
        });
        return result;
    }

    getVisibleKpis() {
        const visible = this.getVisibleIdSet();
        const childrenMap = this.getChildrenMap();
        const result = [];
        // KPIs under expanded KRs
        for (const item of this.getVisibleKrs()) {
            if (!this.state.expandedKrIds.includes(item.node.id)) continue;
            const kpis = (childrenMap.get(item.node.id) || []).filter(
                (c) => c.node_type === "kpi" && visible.has(c.id)
            );
            kpis.forEach((kpi, idx) => {
                result.push({
                    node: kpi,
                    code: `${item.code}.${idx + 1}`,
                    parentId: item.node.id,
                });
            });
        }
        // Direct KPIs under expanded Objectives
        const objectives = this.getVisibleObjectives();
        objectives.forEach((obj, objIdx) => {
            if (!this.state.expandedObjIds.includes(obj.id)) return;
            const directKpis = (childrenMap.get(obj.id) || []).filter(
                (c) => c.node_type === "kpi" && visible.has(c.id)
            );
            directKpis.forEach((kpi, idx) => {
                result.push({
                    node: kpi,
                    code: `O${objIdx + 1}.KPI${idx + 1}`,
                    parentId: obj.id,
                });
            });
        });
        return result;
    }

    getOutlineChildren(parentId) {
        const visible = this.getVisibleIdSet();
        return (this.getChildrenMap().get(parentId) || []).filter((c) =>
            visible.has(c.id)
        );
    }

    // ── Formatting & Card Styling ───────────────────────────────────────
    getStatusLabel(status) {
        return (STATUS_META[status] || STATUS_META.not_started).label;
    }

    getStatusClass(status) {
        return (STATUS_META[status] || STATUS_META.not_started).cls;
    }

    getCardStyle(node) {
        const theme = getDossierTheme(node.color);
        const lensId = this.state.lensValueId;
        let extra = "";
        if (lensId && (node.aligned_value_ids || []).includes(lensId)) {
            const val = this.getValuesById().get(lensId);
            const vTheme = getDossierTheme(val?.color || "#2563eb");
            extra = ` box-shadow: ${vTheme.ringShadow};`;
        }
        return `border-left: 4px solid ${theme.accent}; background-color: #ffffff;${extra}`;
    }

    isLensDimmed(node) {
        const lensId = this.state.lensValueId;
        if (!lensId) return false;
        return !(node.aligned_value_ids || []).includes(lensId);
    }

    isLensHighlighted(node) {
        const lensId = this.state.lensValueId;
        if (!lensId) return false;
        return (node.aligned_value_ids || []).includes(lensId);
    }

    getCycleCode(cycleId) {
        return this.getCyclesById().get(cycleId)?.code || "";
    }

    getNodeDepartments(node) {
        const deptsById = this.getDepartmentsById();
        return (node.effective_department_ids || [])
            .map((id) => deptsById.get(id))
            .filter(Boolean);
    }

    getNodeAssignees(node) {
        const usersById = this.getUsersById();
        return (node.effective_assignee_ids || [])
            .map((id) => usersById.get(id))
            .filter(Boolean)
            .slice(0, 4);
    }

    getNodeValues(node) {
        const valuesById = this.getValuesById();
        return (node.aligned_value_ids || [])
            .map((id) => valuesById.get(id))
            .filter(Boolean);
    }

    getUserInitials(name) {
        return getInitials(name);
    }

    formatMetric(value, unit) {
        return formatMetricValue(value, unit);
    }

    getChildCount(nodeId) {
        const visible = this.getVisibleIdSet();
        return (this.getChildrenMap().get(nodeId) || []).filter((c) =>
            visible.has(c.id)
        ).length;
    }

    canAddChild(node) {
        const perms = this.state.data?.permissions;
        if (!perms) return false;
        if (perms.is_admin) return true;
        if (!perms.is_contributor) return false;
        if (node.node_type === "objective") {
            return (
                node.is_transversal ||
                (node.effective_department_ids || []).some((did) =>
                    (perms.user_department_ids || []).includes(did)
                ) ||
                (node.effective_assignee_ids || []).includes(perms.user_id)
            );
        }
        if (node.node_type === "key_result") {
            return Boolean(node.can_edit);
        }
        return false;
    }

    // ── SVG Connectors ──────────────────────────────────────────────────
    _recomputeConnectors() {
        const board = this.boardRef();
        if (!board || this.state.viewMode !== "cascade") {
            if (this.state.connectors.length) {
                this.state.connectors = [];
            }
            return;
        }
        const boardRect = board.getBoundingClientRect();
        if (!boardRect.width || !boardRect.height) return;

        const edges = [];
        const links = [
            ...this.getVisibleKrs().map((k) => ({ parentId: k.parentId, childId: k.node.id })),
            ...this.getVisibleKpis().map((k) => ({ parentId: k.parentId, childId: k.node.id })),
        ];

        const lensId = this.state.lensValueId;
        const nodesById = this.getNodesById();

        for (const link of links) {
            const pEl = board.querySelector(`[data-node-id="${link.parentId}"]`);
            const cEl = board.querySelector(`[data-node-id="${link.childId}"]`);
            if (!pEl || !cEl) continue;

            const pRect = pEl.getBoundingClientRect();
            const cRect = cEl.getBoundingClientRect();
            const x1 = pRect.right - boardRect.left;
            const y1 = pRect.top + pRect.height / 2 - boardRect.top;
            const x2 = cRect.left - boardRect.left;
            const y2 = cRect.top + cRect.height / 2 - boardRect.top;
            const dx = Math.max(24, (x2 - x1) * 0.5);
            const path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;

            const pNode = nodesById.get(link.parentId);
            const cNode = nodesById.get(link.childId);
            const dimmed =
                Boolean(lensId) &&
                !((pNode?.aligned_value_ids || []).includes(lensId) ||
                    (cNode?.aligned_value_ids || []).includes(lensId));

            edges.push({
                key: `${link.parentId}-${link.childId}`,
                path,
                dimmed,
                atRisk: Boolean(cNode?.is_at_risk),
            });
        }
        this.state.connectors = edges;
    }

    // ── Event Handlers ──────────────────────────────────────────────────
    toggleYear(year) {
        const next = new Set(this.state.selectedYears);
        if (next.has(year)) {
            if (next.size > 1) next.delete(year);
        } else {
            next.add(year);
        }
        this.state.selectedYears = Array.from(next).sort((a, b) => a - b);
    }

    toggleSemester(sem) {
        const next = new Set(this.state.selectedSemesters);
        if (next.has(sem)) {
            next.delete(sem);
        } else {
            next.add(sem);
        }
        this.state.selectedSemesters = Array.from(next);
    }

    toggleStrictMode() {
        this.state.strictMode = !this.state.strictMode;
    }

    onTeamFilterChange(ev) {
        this.state.teamFilter = ev.target.value;
    }

    onUserFilterChange(ev) {
        this.state.userFilter = ev.target.value;
    }

    onSearchInput(ev) {
        this.state.searchQuery = ev.target.value;
    }

    toggleValueLens(valueId) {
        this.state.lensValueId = this.state.lensValueId === valueId ? null : valueId;
    }

    setViewMode(mode) {
        this.state.viewMode = mode;
    }

    toggleObjExpand(objId) {
        const idx = this.state.expandedObjIds.indexOf(objId);
        if (idx >= 0) {
            this.state.expandedObjIds = this.state.expandedObjIds.filter((id) => id !== objId);
        } else {
            this.state.expandedObjIds = [...this.state.expandedObjIds, objId];
        }
    }

    toggleKrExpand(krId) {
        const idx = this.state.expandedKrIds.indexOf(krId);
        if (idx >= 0) {
            this.state.expandedKrIds = this.state.expandedKrIds.filter((id) => id !== krId);
        } else {
            this.state.expandedKrIds = [...this.state.expandedKrIds, krId];
        }
    }

    expandAll() {
        const objs = this.getVisibleObjectives();
        this.state.expandedObjIds = objs.map((o) => o.id);
        this.state.expandedKrIds = this.getVisibleKrs().map((k) => k.node.id);
    }

    collapseAll() {
        this.state.expandedObjIds = [];
        this.state.expandedKrIds = [];
    }

    openNodeDialog(node) {
        this.dialog.add(FormViewDialog, {
            resModel: "horizonte.node",
            resId: node.id,
            title: node.name,
            size: "xl",
            preventEdit: !node.can_edit,
            onRecordSaved: async () => {
                await this.loadData(false);
            },
        });
    }

    openCreateObjective() {
        const activeYear =
            this.state.selectedYears.length > 0
                ? this.state.selectedYears[this.state.selectedYears.length - 1]
                : new Date().getFullYear();
        this.dialog.add(FormViewDialog, {
            resModel: "horizonte.node",
            title: _t("Novo Objetivo Anual"),
            size: "xl",
            context: {
                default_node_type: "objective",
                default_year: activeYear,
            },
            onRecordSaved: async () => {
                await this.loadData(false);
            },
        });
    }

    openCreateChild(parentNode) {
        const childType = parentNode.node_type === "objective" ? "key_result" : "kpi";
        const ctx = {
            default_node_type: childType,
            default_parent_id: parentNode.id,
            default_year: parentNode.effective_year || parentNode.year || new Date().getFullYear(),
        };
        if (parentNode.effective_cycle_id || parentNode.cycle_id) {
            ctx.default_cycle_id = parentNode.effective_cycle_id || parentNode.cycle_id;
        }
        if ((parentNode.department_ids || []).length > 0) {
            ctx.default_department_ids = [[6, 0, parentNode.department_ids]];
        }
        this.dialog.add(FormViewDialog, {
            resModel: "horizonte.node",
            title: childType === "key_result" ? _t("Novo Resultado-Chave (KR)") : _t("Novo KPI"),
            size: "xl",
            context: ctx,
            onRecordSaved: async () => {
                if (parentNode.node_type === "objective" && !this.state.expandedObjIds.includes(parentNode.id)) {
                    this.state.expandedObjIds = [...this.state.expandedObjIds, parentNode.id];
                }
                if (parentNode.node_type === "key_result" && !this.state.expandedKrIds.includes(parentNode.id)) {
                    this.state.expandedKrIds = [...this.state.expandedKrIds, parentNode.id];
                }
                await this.loadData(false);
            },
        });
    }

    async openQuickCheckin(node) {
        await this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Registrar Check-in"),
                res_model: "horizonte.checkin.wizard",
                views: [[false, "form"]],
                target: "new",
                context: {
                    default_node_id: node.id,
                    default_new_value: node.current_value,
                },
            },
            {
                onClose: async () => {
                    await this.loadData(false);
                },
            }
        );
    }

    async syncOdooKpi(node) {
        this.state.syncingNodeId = node.id;
        try {
            await this.orm.call("horizonte.node", "action_sync_odoo_metric", [[node.id]]);
            this.notification.add(_t("KPI '%s' sincronizado com o Odoo.", node.name), {
                type: "success",
            });
            await this.loadData(false);
        } finally {
            this.state.syncingNodeId = null;
        }
    }

    async openSnapshotWizard() {
        await this.actionService.doAction("nuvemjr_horizonte.action_horizonte_snapshot_wizard", {
            onClose: async () => {
                await this.loadData(false);
            },
        });
    }

    async openIdentityView() {
        await this.actionService.doAction("nuvemjr_horizonte.action_horizonte_era");
    }
}

registry.category("actions").add("nuvemjr_horizonte.strategy_board", StrategyBoardAction);

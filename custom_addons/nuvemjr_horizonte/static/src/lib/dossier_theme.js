/** @odoo-module **/

export function parseHexToRgb(hex) {
    if (!hex) return [0, 88, 189];
    const clean = String(hex).trim().replace(/^#/, "");
    if (/^[0-9a-fA-F]{3}$/.test(clean)) {
        return [
            parseInt(clean[0] + clean[0], 16),
            parseInt(clean[1] + clean[1], 16),
            parseInt(clean[2] + clean[2], 16),
        ];
    }
    if (/^[0-9a-fA-F]{6,8}$/.test(clean)) {
        return [
            parseInt(clean.slice(0, 2), 16),
            parseInt(clean.slice(2, 4), 16),
            parseInt(clean.slice(4, 6), 16),
        ];
    }
    return [0, 88, 189];
}

export function getDossierTheme(hex) {
    const [r, g, b] = parseHexToRgb(hex || "#0058bd");
    const rgba = (a) => `rgba(${r}, ${g}, ${b}, ${a})`;
    const safeHex = hex && /^#[0-9a-fA-F]{3,8}$/.test(hex) ? hex : "#0058bd";
    return {
        rawHex: safeHex,
        accent: safeHex,
        folderBg: rgba(0.06),
        folderBorder: rgba(0.28),
        badgeBg: rgba(0.12),
        badgeBorder: rgba(0.32),
        badgeText: safeHex,
        ringShadow: `0 0 0 3px ${rgba(0.38)}, 0 8px 20px ${rgba(0.18)}`,
    };
}

export function getInitials(name) {
    if (!name) return "?";
    const parts = String(name).trim().split(/\s+/).filter(Boolean);
    if (parts.length === 0) return "?";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function formatMetricValue(value, unit) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
        return "—";
    }
    const num = Number(value);
    const formatted = Number.isInteger(num)
        ? num.toLocaleString("pt-BR")
        : num.toLocaleString("pt-BR", { maximumFractionDigits: 2 });
    if (!unit) return formatted;
    if (unit === "R$") return `R$ ${formatted}`;
    if (unit === "%") return `${formatted}%`;
    return `${formatted} ${unit}`;
}

export function getActiveEraForYears(eras, years) {
    if (!eras || eras.length === 0) return null;
    const targetYear = years && years.length > 0 ? Math.max(...years) : new Date().getFullYear();
    const match = eras.find(
        (e) => e.start_year <= targetYear && (!e.end_year || e.end_year >= targetYear)
    );
    if (match) return match;
    const current = eras.find((e) => e.is_current);
    if (current) return current;
    return eras[0];
}

export function filterVisibleIds(nodes, cyclesById, { years, semesters, strict }) {
    const visible = new Set();
    const yearSet = new Set(years || []);
    const semSet = new Set(semesters || []);

    for (const n of nodes) {
        if (!n.parent_id && n.node_type === "objective") {
            if (yearSet.size === 0 || (n.year && yearSet.has(n.year))) {
                visible.add(n.id);
            }
        }
    }

    let changed = true;
    while (changed) {
        changed = false;
        for (const n of nodes) {
            if (!n.parent_id || !visible.has(n.parent_id) || visible.has(n.id)) continue;
            if (strict && n.cycle_id) {
                const c = cyclesById.get(n.cycle_id);
                const yearMatch = yearSet.size === 0 || (c && yearSet.has(c.year));
                const semMatch = semSet.size === 0 || (c && semSet.has(c.semester));
                if (!c || !yearMatch || !semMatch) continue;
            }
            visible.add(n.id);
            changed = true;
        }
    }
    return visible;
}

export function nodeMatchesTeam(node, teamFilter, byId) {
    if (!teamFilter || teamFilter === "all") return true;
    if (teamFilter === "transversal") {
        return Boolean(node.is_transversal);
    }
    const deptId = Number(teamFilter);
    if ((node.department_ids || []).includes(deptId)) return true;
    if (node.node_type === "kpi" && node.parent_id && byId) {
        const parent = byId.get(node.parent_id);
        if (parent && (node.department_ids || []).length === 0) {
            return nodeMatchesTeam(parent, teamFilter, byId);
        }
    }
    return false;
}

export function nodeMatchesUser(node, userFilter, byId) {
    if (!userFilter || userFilter === "all") return true;
    const uid = Number(userFilter);
    if ((node.assignee_ids || []).includes(uid)) return true;
    if (node.node_type === "kpi" && node.parent_id && byId) {
        const parent = byId.get(node.parent_id);
        if (parent) return nodeMatchesUser(parent, userFilter, byId);
    }
    return false;
}

export function filterStrategyNodes(nodes, byId, childrenMap, baseVisible, { searchQuery, teamFilter, userFilter }) {
    const q = (searchQuery || "").trim().toLowerCase();
    const hasTeam = Boolean(teamFilter && teamFilter !== "all");
    const hasUser = Boolean(userFilter && userFilter !== "all");
    const hasQuery = q.length > 0;

    if (!hasTeam && !hasUser && !hasQuery) {
        return baseVisible;
    }

    const matched = new Set();
    for (const id of baseVisible) {
        const n = byId.get(id);
        if (!n) continue;
        const mSearch =
            !hasQuery ||
            (n.name || "").toLowerCase().includes(q) ||
            (n.description || "").toLowerCase().includes(q);
        const mTeam = nodeMatchesTeam(n, teamFilter, byId);
        const mUser = nodeMatchesUser(n, userFilter, byId);

        if (mSearch && mTeam && mUser) {
            matched.add(n.id);
            let cur = n.parent_id;
            while (cur) {
                matched.add(cur);
                cur = byId.get(cur)?.parent_id || null;
            }
            if (n.node_type === "key_result") {
                for (const child of childrenMap.get(n.id) || []) {
                    if (baseVisible.has(child.id) && nodeMatchesUser(child, userFilter, byId)) {
                        matched.add(child.id);
                    }
                }
            }
            if (n.node_type === "objective" && !hasTeam && !hasUser) {
                for (const child of childrenMap.get(n.id) || []) {
                    if (baseVisible.has(child.id)) {
                        matched.add(child.id);
                        for (const kpi of childrenMap.get(child.id) || []) {
                            if (baseVisible.has(kpi.id)) matched.add(kpi.id);
                        }
                    }
                }
            }
        }
    }
    return matched;
}

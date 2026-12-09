/** @odoo-module **/

import { Component, proxy } from "@odoo/owl";
import { cookie } from "@web/core/browser/cookie";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";

/**
 * Alternador nativo de modo claro/escuro no systray do WebClient.
 * Atualiza o cookie `color_scheme`, persiste no usuário (`social_dark_mode`)
 * e recarrega o cliente para servir o bundle nativo (`web.assets_web_dark`
 * ou `web.assets_web`).
 */
export class ColorSchemeSystray extends Component {
    static template = "nuvemjr_marketing_agency.ColorSchemeSystray";

    setup() {
        this.orm = useService("orm");
        const initialScheme = cookie.get("color_scheme") || session.color_scheme || "light";
        this.state = proxy({
            dark: initialScheme === "dark",
            busy: false,
        });
    }

    async toggle() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        const nextDark = !this.state.dark;
        const nextScheme = nextDark ? "dark" : "light";
        cookie.set("color_scheme", nextScheme, 31536000);
        try {
            await this.orm.call("res.users", "set_social_dark_mode", [nextDark]);
        } catch {
            // Cookie já aplicado; falha de persistência remota não bloqueia a troca de tema.
        }
        window.location.reload();
    }
}

registry.category("systray").add(
    "nuvemjr_marketing_agency.ColorSchemeSystray",
    { Component: ColorSchemeSystray },
    { sequence: 60 }
);

import { Component, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { supportLog } from "./support_log";

export class InternalSupportSystray extends Component {
    static template = "helpdesk_internal_support.Systray";
    static props = {};

    setup() {
        this.support = useService("internal_support");
        this.log = useState(supportLog);
    }

    get title() {
        return this.log.errors.length
            ? _t("Contact Support: report an issue, ask for an improvement or a data update (%s recent error(s) will be attached). Ctrl+click opens a new tab.", this.log.errors.length)
            : _t("Contact Support: report an issue, ask for an improvement or a data update. Ctrl+click opens a new tab.");
    }

    onClick(ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey) {
            this.support.openInNewTab();
        } else {
            this.support.open();
        }
    }

    onAuxClick(ev) {
        if (ev.button === 1) {
            ev.preventDefault();
            this.support.openInNewTab();
        }
    }
}

// Systray items are shown in reverse sequence order: 26 sits just left of the chat icon (25).
registry.category("systray").add(
    "helpdesk_internal_support.systray",
    {
        Component: InternalSupportSystray,
        isDisplayed: () => user.isInternalUser,
    },
    { sequence: 26 }
);

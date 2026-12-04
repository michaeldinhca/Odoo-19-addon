import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { session } from "@web/session";
import { InternalSupportDialog } from "./support_dialog";
import { clip, now, push, supportLog } from "./support_log";

const HANDOFF_PREFIX = "o_hisupport_";
const HANDOFF_TTL = 10 * 60 * 1000;

// --------------------------------------------------------------------------
// Snapshot of where the user is
// --------------------------------------------------------------------------
function collectSnapshot(env) {
    const controller = env.services.action?.currentController;
    const state = router.current || {};
    const action = controller?.action || {};
    let resId = controller?.currentState?.resId || controller?.props?.resId || state.resId;
    if (typeof resId !== "number") {
        resId = Number.isInteger(Number(resId)) && Number(resId) > 0 ? Number(resId) : false;
    }
    const viewType = controller?.view?.type || state.view_type || false;
    const model = controller?.props?.resModel || state.model || action.res_model || false;
    return {
        url: browser.location.href,
        title: document.title,
        display_name: controller?.displayName || false,
        model,
        res_id: resId,
        view_type: viewType,
        action: {
            id: action.id || false,
            xml_id: action.xml_id || false,
            name: action.name || action.display_name || false,
            type: action.type || false,
            tag: action.tag || false,
        },
        user: {
            id: user.userId,
            name: user.name,
            login: user.login,
            company: user.activeCompany?.name,
            companies: (user.activeCompanies || []).map((c) => c.name),
        },
        server_version: session.server_version || false,
        client: {
            time: new Date().toString(),
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            user_agent: navigator.userAgent,
            language: navigator.language,
            screen: `${screen.width}x${screen.height}@${window.devicePixelRatio || 1}`,
            viewport: `${window.innerWidth}x${window.innerHeight}`,
            online: navigator.onLine,
            debug: env.debug || "",
        },
        errors: [...supportLog.errors],
        warnings: [...supportLog.warnings],
        actions: [...supportLog.actions],
        trail: [...supportLog.trail],
    };
}

// --------------------------------------------------------------------------
// Service
// --------------------------------------------------------------------------
export const internalSupportService = {
    dependencies: ["dialog", "notification", "action"],
    start(env, { dialog, notification }) {
        // Log warnings shown to the user (e.g. "Invalid fields", failed checks).
        const originalAdd = notification.add;
        notification.add = (message, options = {}) => {
            if (["danger", "warning"].includes(options.type)) {
                push("warnings", {
                    time: now(),
                    type: options.type,
                    title: clip(options.title, 200),
                    message: clip(message?.toString?.() ?? message),
                });
            }
            return originalAdd(message, options);
        };

        env.bus.addEventListener("ACTION_MANAGER:UI-UPDATED", () => {
            browser.setTimeout(() => {
                const url = browser.location.href;
                if (supportLog.trail[0]?.url === url) {
                    return;
                }
                push("trail", { time: now(), url, title: document.title });
            }, 300);
        });

        let isOpen = false;
        function open({ snapshot, draft } = {}) {
            if (isOpen) {
                return;
            }
            isOpen = true;
            const shot = snapshot || collectSnapshot(env);
            dialog.add(
                InternalSupportDialog,
                {
                    snapshot: shot,
                    draft: draft || {},
                    openInNewTab: (newDraft) => openInNewTab({ snapshot: shot, draft: newDraft }),
                },
                { onClose: () => (isOpen = false) }
            );
        }

        function openInNewTab({ snapshot, draft } = {}) {
            const key = `${HANDOFF_PREFIX}${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
            const payload = { ts: Date.now(), snapshot: snapshot || collectSnapshot(env), draft: draft || {} };
            try {
                browser.localStorage.setItem(key, JSON.stringify(payload));
            } catch {
                notification.add(_t("Could not open a new tab, the pop-up opens here instead."), {
                    type: "warning",
                });
                open(payload);
                return false;
            }
            // The tab name carries the key so only the new tab picks up this request.
            const tab = browser.open(payload.snapshot.url || browser.location.href, key);
            if (!tab) {
                browser.localStorage.removeItem(key);
                notification.add(_t("Your browser blocked the new tab, the pop-up opens here instead."), {
                    type: "warning",
                });
                open(payload);
                return false;
            }
            return true;
        }

        // Clean old hand-offs, then check whether this tab was opened for a support request.
        try {
            for (const key of Object.keys(browser.localStorage)) {
                if (key.startsWith(HANDOFF_PREFIX)) {
                    const ts = Number(key.slice(HANDOFF_PREFIX.length).split("_")[0]);
                    if (!ts || Date.now() - ts > HANDOFF_TTL) {
                        browser.localStorage.removeItem(key);
                    }
                }
            }
        } catch {
            // localStorage unavailable
        }
        if (window.name && window.name.startsWith(HANDOFF_PREFIX)) {
            const key = window.name;
            window.name = "";
            let payload = null;
            try {
                payload = JSON.parse(browser.localStorage.getItem(key) || "null");
                browser.localStorage.removeItem(key);
            } catch {
                payload = null;
            }
            if (payload) {
                // The dialog container shows queued dialogs as soon as the web client mounts.
                browser.setTimeout(() => open(payload), 0);
            }
        }

        return {
            log: supportLog,
            open,
            openInNewTab,
            collect: () => collectSnapshot(env),
        };
    },
};

registry.category("services").add("internal_support", internalSupportService);

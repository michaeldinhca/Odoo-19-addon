import { reactive } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { ConnectionAbortedError, RPCError, rpcBus } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";

const LOG_KEY = "helpdesk_internal_support.log";
const MAX = { errors: 15, warnings: 15, actions: 20, trail: 20 };
const MAX_TRACEBACK = 6000;
const MAX_TEXT = 1500;

// RPC methods that only read data; anything else is logged as a user action.
const READ_METHODS = new Set([
    "web_search_read", "web_read", "web_read_group", "read", "read_group", "search",
    "search_read", "search_count", "name_search", "web_name_search", "onchange", "fields_get",
    "get_views", "has_access", "has_group", "default_get", "formatted_read_group",
    "formatted_read_grouping_sets", "check_access_rights", "load_views", "get_formview_action",
]);

export function clip(value, size = MAX_TEXT) {
    const text = value === undefined || value === null ? "" : String(value);
    return text.length > size ? text.slice(0, size) + "…" : text;
}

export function now() {
    return new Date().toLocaleString();
}

function loadLog() {
    try {
        const stored = JSON.parse(browser.sessionStorage.getItem(LOG_KEY) || "{}");
        return {
            errors: stored.errors || [],
            warnings: stored.warnings || [],
            actions: stored.actions || [],
            trail: stored.trail || [],
        };
    } catch {
        return { errors: [], warnings: [], actions: [], trail: [] };
    }
}

/** Shared, reactive log so the systray badge updates when an error is caught. */
export const supportLog = reactive(loadLog());

function saveLog() {
    try {
        browser.sessionStorage.setItem(LOG_KEY, JSON.stringify(supportLog));
    } catch {
        // Storage full or blocked: the in-memory log still works for this page.
    }
}

export function push(list, entry) {
    supportLog[list].unshift(entry);
    supportLog[list].splice(MAX[list]);
    saveLog();
}

export function clearReportedErrors() {
    supportLog.errors.splice(0);
    supportLog.warnings.splice(0);
    saveLog();
}

// --------------------------------------------------------------------------
// Capture: server errors, actions, client errors, warnings, navigation
// --------------------------------------------------------------------------
function describeIds(args) {
    const ids = Array.isArray(args) ? args[0] : undefined;
    if (Array.isArray(ids) && ids.every((id) => typeof id === "number")) {
        return ids.length > 10 ? `ids ${ids.slice(0, 10).join(", ")} … (${ids.length})` : `ids ${ids.join(", ")}`;
    }
    if (typeof ids === "number") {
        return `id ${ids}`;
    }
    return "";
}

rpcBus.addEventListener("RPC:RESPONSE", ({ detail }) => {
    const { data, error } = detail;
    const params = data?.params || {};
    const method = params.method;
    if (method && !READ_METHODS.has(method)) {
        push("actions", {
            time: now(),
            model: params.model,
            method,
            ids: describeIds(params.args),
            failed: Boolean(error),
        });
    }
    if (!error || error instanceof ConnectionAbortedError) {
        return;
    }
    if (params.hisupport_call) {
        return; // errors of the support pop-up itself are shown in the pop-up
    }
    push("errors", {
        time: now(),
        kind: error instanceof RPCError ? "server" : "network",
        name: error.exceptionName || error.data?.name || error.name,
        message: clip(error.data?.message || error.message),
        model: params.model,
        method,
        ids: describeIds(params.args),
        traceback: clip(error.data?.debug, MAX_TRACEBACK),
    });
});

registry.category("error_handlers").add(
    "helpdesk_internal_support.capture",
    (env, uncaughtError, originalError) => {
        // Server errors are already logged from the RPC bus with their call details.
        if (!(originalError instanceof RPCError)) {
            push("errors", {
                time: now(),
                kind: "client",
                name: originalError?.name || uncaughtError?.name,
                message: clip(originalError?.message || uncaughtError?.message),
                traceback: clip(uncaughtError?.traceback || originalError?.stack, MAX_TRACEBACK),
            });
        }
        return false; // never handle it, let Odoo show its usual dialog
    },
    { sequence: 0 }
);

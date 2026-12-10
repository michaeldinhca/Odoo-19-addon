import { Component, onWillStart, useExternalListener, useRef, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { MultiRecordSelector } from "@web/core/record_selectors/multi_record_selector";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { clearReportedErrors } from "./support_log";

const MAX_FILES = 10;
const MAX_FILE_SIZE = 15 * 1024 * 1024;
let nextFileId = 1;

// What the user can ask for. Labels are functions so they are translated at render time.
export const REQUEST_TYPES = [
    {
        key: "issue",
        icon: "fa-bug",
        label: () => _t("Something is wrong"),
        hint: () => _t("An error, a wrong result or a step that does not work"),
        descriptionLabel: () => _t("What happened?"),
        placeholder: () =>
            _t("What were you trying to do, what happened instead, and the steps to get there. Paste screenshots with Ctrl+V."),
    },
    {
        key: "enhancement",
        icon: "fa-lightbulb-o",
        label: () => _t("Improvement idea"),
        hint: () => _t("A new feature, field, report or a better way to work"),
        descriptionLabel: () => _t("What would you like?"),
        placeholder: () =>
            _t("What should change or be added, and why? Who would use it and how often? An example or a mock-up helps."),
    },
    {
        key: "data",
        icon: "fa-database",
        label: () => _t("Update or fix data"),
        hint: () => _t("Change records, import a list, fix wrong values"),
        descriptionLabel: () => _t("What data needs to change?"),
        placeholder: () =>
            _t("Which records and fields, the current value and the correct value. For many records, attach a spreadsheet."),
    },
    {
        key: "question",
        icon: "fa-question-circle",
        label: () => _t("Question / how-to"),
        hint: () => _t("Not sure how to do something"),
        descriptionLabel: () => _t("Your question"),
        placeholder: () => _t("What do you want to do or know? Tell us where you are stuck."),
    },
];

function readAsDataUrl(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

function stamp() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

export class InternalSupportDialog extends Component {
    static template = "helpdesk_internal_support.Dialog";
    static components = { Dialog, MultiRecordSelector };
    static props = {
        snapshot: Object,
        draft: { type: Object, optional: true },
        openInNewTab: Function,
        close: Function,
    };

    setup() {
        this.notification = useService("notification");
        this.fileInput = useRef("fileInput");
        const draft = this.props.draft || {};
        this.subjectTouched = Boolean(draft.subject);
        this.state = useState({
            subject: draft.subject || "",
            description: draft.description || "",
            priority: draft.priority || "1",
            requestType: draft.requestType || "issue",
            ccUserIds: Array.isArray(draft.ccUserIds) ? draft.ccUserIds : [],
            includeContext: true,
            showDetails: false,
            files: [],
            loading: true,
            teamName: false,
            projectName: false,
            record: {},
            submitting: false,
            capturing: false,
            dragging: false,
            error: false,
        });
        this.canCapture = Boolean(navigator.mediaDevices?.getDisplayMedia);
        useExternalListener(document, "paste", this.onPaste);

        onWillStart(async () => {
            try {
                const result = await rpc("/helpdesk_internal_support/prepare", {
                    model: this.snapshot.model || false,
                    res_id: this.snapshot.res_id || false,
                    hisupport_call: true,
                });
                this.state.teamName = result.team_name;
                this.state.projectName = result.project_name;
                this.state.record = result.record || {};
            } catch (error) {
                this.state.error = error.data?.message || error.message;
            } finally {
                this.state.loading = false;
            }
            if (!this.subjectTouched) {
                this.state.subject = this.defaultSubject();
            }
        });
    }

    get snapshot() {
        return this.props.snapshot;
    }

    get whereLabel() {
        const record = this.state.record;
        if (record.display_name) {
            return record.display_name;
        }
        return this.snapshot.display_name || this.snapshot.title || _t("Current page");
    }

    get whereModel() {
        const record = this.state.record;
        if (record.model_label) {
            return record.res_id ? `${record.model_label} #${record.res_id}` : record.model_label;
        }
        return this.snapshot.view_type ? _t("%s view", this.snapshot.view_type) : "";
    }

    get requestTypes() {
        return REQUEST_TYPES;
    }

    get currentType() {
        return REQUEST_TYPES.find((t) => t.key === this.state.requestType) || REQUEST_TYPES[0];
    }

    get ccDomain() {
        return [["share", "=", false], ["id", "!=", user.userId]];
    }

    setRequestType(key) {
        this.state.requestType = key;
        if (!this.subjectTouched) {
            this.state.subject = this.defaultSubject();
        }
    }

    updateCc(ids) {
        this.state.ccUserIds = ids;
    }

    get errorCount() {

        return (this.snapshot.errors || []).length;
    }

    defaultSubject() {
        const record = this.state.record;
        const where = record.display_name
            ? `${record.model_label} ${record.display_name}`
            : this.snapshot.display_name || "";
        switch (this.state.requestType) {
            case "enhancement":
                return where ? _t("Improvement for %s", record.model_label || where) : _t("Improvement idea");
            case "data":
                return where ? _t("Data update on %s", where) : _t("Data update");
            case "question":
                return where ? _t("Question about %s", where) : _t("Question");
        }
        let subject = where ? _t("Issue on %s", where) : _t("Support request");
        const lastError = (this.snapshot.errors || [])[0];
        if (lastError?.message) {
            subject += `: ${String(lastError.message).split("\n")[0].slice(0, 90)}`;
        }
        return subject;
    }

    onSubjectInput() {
        this.subjectTouched = true;
    }

    toggleDetails() {
        this.state.showDetails = !this.state.showDetails;
    }

    // ------------------------------------------------------------------
    // Files: paste, drop, browse, screen capture
    // ------------------------------------------------------------------
    async addFiles(fileList) {
        for (const file of fileList) {
            if (this.state.files.length >= MAX_FILES) {
                this.notification.add(_t("You can attach at most %s files.", MAX_FILES), { type: "warning" });
                return;
            }
            if (file.size > MAX_FILE_SIZE) {
                this.notification.add(_t("%s is larger than 15 MB and was not added.", file.name), {
                    type: "warning",
                });
                continue;
            }
            const isImage = (file.type || "").startsWith("image/");
            let name = file.name || "file";
            if (isImage && /^image\.\w+$/i.test(name)) {
                name = `screenshot-${stamp()}.${name.split(".").pop()}`;
            }
            const dataUrl = await readAsDataUrl(file);
            this.state.files.push({ id: nextFileId++, name, size: file.size, isImage, dataUrl });
        }
    }

    removeFile(id) {
        const index = this.state.files.findIndex((f) => f.id === id);
        if (index >= 0) {
            this.state.files.splice(index, 1);
        }
    }

    onPaste(ev) {
        const files = [...(ev.clipboardData?.files || [])];
        if (!files.length) {
            return; // plain text: let the browser paste it
        }
        ev.preventDefault();
        this.addFiles(files);
    }

    onDragOver(ev) {
        ev.preventDefault();
        this.state.dragging = true;
    }

    onDragLeave(ev) {
        if (!ev.currentTarget.contains(ev.relatedTarget)) {
            this.state.dragging = false;
        }
    }

    onDrop(ev) {
        ev.preventDefault();
        this.state.dragging = false;
        this.addFiles([...(ev.dataTransfer?.files || [])]);
    }

    openFilePicker() {
        this.fileInput.el.click();
    }

    async onFileInput(ev) {
        await this.addFiles([...ev.target.files]);
        ev.target.value = "";
    }

    async captureScreen() {
        this.state.capturing = true;
        // Hide the pop-up so it is not in the picture.
        document.body.classList.add("o_hisupport_capturing");
        let stream;
        try {
            stream = await navigator.mediaDevices.getDisplayMedia({
                video: { displaySurface: "browser" },
                audio: false,
                preferCurrentTab: true,
                selfBrowserSurface: "include",
            });
            const video = document.createElement("video");
            video.muted = true;
            video.srcObject = stream;
            await video.play();
            await new Promise((resolve) => setTimeout(resolve, 500));
            const canvas = document.createElement("canvas");
            canvas.width = video.videoWidth;
            canvas.height = video.videoHeight;
            canvas.getContext("2d").drawImage(video, 0, 0);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
            if (blob) {
                await this.addFiles([new File([blob], `screenshot-${stamp()}.png`, { type: "image/png" })]);
            }
        } catch (error) {
            if (error?.name !== "NotAllowedError" && error?.name !== "AbortError") {
                this.notification.add(_t("The screen could not be captured: %s", error.message), {
                    type: "warning",
                });
            }
        } finally {
            stream?.getTracks().forEach((track) => track.stop());
            document.body.classList.remove("o_hisupport_capturing");
            this.state.capturing = false;
        }
    }

    // ------------------------------------------------------------------
    // Actions
    // ------------------------------------------------------------------
    openNewTab() {
        const opened = this.props.openInNewTab({
            subject: this.subjectTouched ? this.state.subject : "",
            description: this.state.description,
            priority: this.state.priority,
            requestType: this.state.requestType,
            ccUserIds: this.state.ccUserIds,
        });
        if (opened) {
            this.props.close();
        }
    }

    async submit() {
        this.state.error = false;
        if (!this.state.subject.trim()) {
            this.state.error = _t("Please enter a subject.");
            return;
        }
        this.state.submitting = true;
        try {
            const result = await rpc("/helpdesk_internal_support/submit", {
                subject: this.state.subject,
                description: this.state.description,
                priority: this.state.priority,
                request_type: this.state.requestType,
                cc_user_ids: this.state.ccUserIds,
                include_context: this.state.includeContext,
                context: this.state.includeContext ? this.snapshot : {},
                attachments: this.state.files.map((f) => ({
                    name: f.name,
                    data: f.dataUrl.split(",")[1],
                })),
                hisupport_call: true,
            });
            clearReportedErrors();
            let message;
            if (result.team_name && result.project_name) {
                message = _t("Ticket #%(ref)s was sent to %(team)s and a task was added to %(project)s. They will get back to you.", {
                    ref: result.ref,
                    team: result.team_name,
                    project: result.project_name,
                });
            } else if (result.project_name) {
                message = _t("A task was added to %(project)s. They will get back to you.", {
                    project: result.project_name,
                });
            } else {
                message = _t("Ticket #%(ref)s was sent to %(team)s. They will get back to you.", {
                    ref: result.ref,
                    team: result.team_name,
                });
            }
            this.notification.add(message,
                { type: "success", title: _t("Support request sent") }
            );
            this.props.close();
        } catch (error) {
            this.state.error = error.data?.message || error.message;
        } finally {
            this.state.submitting = false;
        }
    }
}

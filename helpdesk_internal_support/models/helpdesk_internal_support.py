import base64
import binascii
import json
import logging
import re

from markupsafe import Markup, escape

from odoo import _, api, models
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.tools.mimetypes import guess_mimetype

_logger = logging.getLogger(__name__)

TEAM_PARAM = 'helpdesk_internal_support.team_id'
PROJECT_PARAM = 'helpdesk_internal_support.project_id'
PRIORITIES = ('0', '1', '2', '3')
MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
MAX_CONTEXT_BYTES = 2 * 1024 * 1024
MAX_SUBJECT = 200
MAX_TEXT = 300
MAX_TRACEBACK_IN_DESCRIPTION = 2500
MAX_LIST_ITEMS = 20
MAX_CC = 20
# Request types offered in the pop-up; the label is also the Helpdesk tag put on the ticket.
REQUEST_TYPES = {
    'issue': 'Issue',
    'enhancement': 'Enhancement',
    'data': 'Data Update',
    'question': 'Question',
}
# Fields shown in the record summary when the record has them (SO, PO, invoice, task, ...).
SUMMARY_FIELDS = (
    'state', 'partner_id', 'user_id', 'amount_total', 'date_order', 'invoice_date',
    'origin', 'project_id', 'stage_id', 'company_id',
)
# Content that a browser could run if served inline is stored as plain text.
UNSAFE_MIMETYPE = re.compile(r'(html|xml|svg|javascript|ecmascript)', re.IGNORECASE)


def _clip(value, size=MAX_TEXT):
    text = '' if value is None else str(value)
    text = text.strip()
    return text if len(text) <= size else text[:size] + '…'


class HelpdeskInternalSupport(models.AbstractModel):
    _name = 'helpdesk.internal.support'
    _description = 'Internal Support Request'

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    @api.model
    def _get_support_team(self):
        team_id = self.env['ir.config_parameter'].sudo().get_param(TEAM_PARAM)
        try:
            team_id = int(team_id or 0)
        except ValueError:
            team_id = 0
        # sudo: reporters have no Helpdesk rights by design, the team is only read to route tickets.
        return self.env['helpdesk.team'].sudo().browse(team_id).exists()

    @api.model
    def _get_support_project(self):
        """Project that also gets a task for every request (optional)."""
        project_id = self.env['ir.config_parameter'].sudo().get_param(PROJECT_PARAM)
        try:
            project_id = int(project_id or 0)
        except ValueError:
            project_id = 0
        # sudo: reporters may have no Project rights, the project is only read to route the task.
        project = self.env['project.project'].sudo().browse(project_id).exists()
        return project if project.active else project.browse()

    @api.model
    def _check_reporter(self):
        if not self.env.user._is_internal():
            raise AccessError(_("Only internal users can send a support request."))

    # ------------------------------------------------------------------
    # Record summary (read with the reporter's own rights)
    # ------------------------------------------------------------------
    @api.model
    def _format_value(self, record, field):
        value = record[field.name]
        if not value and field.type not in ('monetary', 'float', 'integer'):
            return ''
        if field.type == 'many2one':
            return value.display_name or ''
        if field.type in ('one2many', 'many2many'):
            return ', '.join(value[:5].mapped('display_name'))
        if field.type == 'selection':
            return dict(field._description_selection(self.env)).get(value, value)
        if field.type == 'monetary':
            currency_field = field.get_currency_field(record) if hasattr(field, 'get_currency_field') else field.currency_field
            currency = record[currency_field] if currency_field and currency_field in record._fields else False
            return f"{value:,.2f} {currency.name}" if currency else f"{value:,.2f}"
        return str(value)

    @api.model
    def _record_summary(self, model, res_id):
        if not model or not isinstance(model, str) or model not in self.env:
            return {}
        try:
            res_id = int(res_id)
        except (TypeError, ValueError):
            return {}
        Model = self.env[model]
        if Model._abstract or Model._transient or res_id <= 0:
            return {}
        summary = {
            'model': model,
            'model_label': Model._description or model,
            'res_id': res_id,
            'display_name': False,
            'values': [],
        }
        try:
            record = Model.browse(res_id).exists()
            if not record:
                summary['missing'] = True
                return summary
            record.check_access('read')
            summary['display_name'] = record.display_name
        except (AccessError, MissingError):
            summary['no_access'] = True
            return summary
        for fname in SUMMARY_FIELDS:
            field = record._fields.get(fname)
            if not field or (field.groups and not self.env.su and not self.env.user.has_groups(field.groups)):
                continue
            try:
                value = self._format_value(record, field)
            except (AccessError, MissingError):
                continue
            if value:
                summary['values'].append([field._description_string(self.env), _clip(value)])
        return summary

    @api.model
    def prepare(self, model=None, res_id=None):
        """Data shown in the pop-up before the user sends the request."""
        self._check_reporter()
        team = self._get_support_team()
        project = self._get_support_project()
        return {
            'team_name': team.name if team else False,
            'project_name': project.name if project else False,
            'record': self._record_summary(model, res_id),
        }

    # ------------------------------------------------------------------
    # Ticket description
    # ------------------------------------------------------------------
    @api.model
    def _safe_url(self, url, base_url):
        url = (url or '').strip()
        if url.startswith(base_url + '/') or url == base_url:
            return url
        if url.startswith('/') and not url.startswith('//'):
            return base_url + url
        return False

    @api.model
    def _html_list(self, items):
        if not items:
            return Markup()
        return Markup('<ul>%s</ul>') % Markup().join(Markup('<li>%s</li>') % item for item in items)

    @api.model
    def _request_type_label(self, request_type):
        labels = {
            'issue': _("Issue"),
            'enhancement': _("Enhancement"),
            'data': _("Data Update"),
            'question': _("Question"),
        }
        return labels.get(request_type, request_type)

    @api.model
    def _build_description(self, text, ctx, summary, base_url, request_type='issue', cc_users=None):
        user = self.env.user
        parts = []
        head = [Markup('<b>%s</b> %s') % (_("Request type:"), self._request_type_label(request_type))]
        if cc_users:
            head.append(Markup('<b>%s</b> %s') % (_("CC:"), ', '.join(cc_users.mapped('name'))))
        parts.append(Markup('<p>%s</p>') % Markup('<br/>').join(head))
        if text:
            parts.append(Markup('<p>%s</p>') % Markup('<br/>').join(escape(line) for line in text.splitlines()))
        else:
            parts.append(Markup('<p><i>%s</i></p>') % _("No description given."))

        # Where the user was
        where = []
        page_url = self._safe_url(ctx.get('url'), base_url)
        page_title = _clip(ctx.get('title') or page_url or '')
        if page_url:
            where.append(Markup('%s <a href="%s">%s</a>') % (_("Page:"), page_url, page_title or page_url))
        elif page_title:
            where.append(Markup('%s %s') % (_("Page:"), page_title))
        if summary.get('model'):
            record_url = f"{base_url}/odoo/{summary['model']}/{summary['res_id']}"
            label = summary.get('display_name') or _("Record #%s", summary['res_id'])
            note = ''
            if summary.get('no_access'):
                note = _(" (reporter has no read access)")
            elif summary.get('missing'):
                note = _(" (record no longer exists)")
            where.append(Markup('%s %s: <a href="%s">%s</a> <small>(%s, id %s)</small>%s') % (
                _("Record:"), summary['model_label'], record_url, label, summary['model'], summary['res_id'], note))
        action = ctx.get('action') or {}
        if isinstance(action, dict) and (action.get('name') or action.get('xml_id')):
            where.append(Markup('%s %s <small>%s</small>') % (
                _("Menu / action:"), _clip(action.get('name')), _clip(action.get('xml_id') or action.get('id') or '')))
        if ctx.get('view_type'):
            where.append(Markup('%s %s') % (_("View:"), _clip(ctx['view_type'], 40)))
        if where:
            parts.append(Markup('<h4>%s</h4>') % (
                _("Where it happened") if request_type == 'issue' else _("Where the user was")))
            parts.append(self._html_list(where))
        if summary.get('values'):
            rows = Markup().join(
                Markup('<tr><td><b>%s</b></td><td>%s</td></tr>') % (label, value) for label, value in summary['values'])
            parts.append(Markup('<table class="table table-sm">%s</table>') % rows)

        # Errors and warnings
        errors = [e for e in (ctx.get('errors') or []) if isinstance(e, dict)][:MAX_LIST_ITEMS]
        if errors:
            parts.append(Markup('<h4>%s</h4>') % _("Recent errors (%s)", len(errors)))
            for err in errors:
                head = ' · '.join(filter(None, [
                    _clip(err.get('time'), 40), _clip(err.get('kind'), 20), _clip(err.get('name'), 120)]))
                call = '.'.join(filter(None, [_clip(err.get('model'), 80), _clip(err.get('method'), 80)]))
                block = Markup('<p><b>%s</b><br/>%s') % (head, _clip(err.get('message'), 1500))
                if call:
                    block += Markup('<br/><small>%s %s</small>') % (_("Call:"), call)
                block += Markup('</p>')
                if err.get('traceback'):
                    block += Markup('<pre>%s</pre>') % _clip(err['traceback'], MAX_TRACEBACK_IN_DESCRIPTION)
                parts.append(block)
        warnings = [w for w in (ctx.get('warnings') or []) if isinstance(w, dict)][:MAX_LIST_ITEMS]
        if warnings:
            parts.append(Markup('<h4>%s</h4>') % _("Warnings shown to the user"))
            parts.append(self._html_list([
                ' · '.join(filter(None, [_clip(w.get('time'), 40), _clip(w.get('title')), _clip(w.get('message'), 600)]))
                for w in warnings]))
        actions = [a for a in (ctx.get('actions') or []) if isinstance(a, dict)][:MAX_LIST_ITEMS]
        if actions:
            parts.append(Markup('<h4>%s</h4>') % _("Last actions"))
            parts.append(self._html_list([
                ' · '.join(filter(None, [
                    _clip(a.get('time'), 40),
                    '.'.join(filter(None, [_clip(a.get('model'), 80), _clip(a.get('method'), 80)])),
                    _clip(a.get('ids'), 120),
                    _("failed") if a.get('failed') else '',
                ])) for a in actions]))
        trail = [t for t in (ctx.get('trail') or []) if isinstance(t, dict)][:MAX_LIST_ITEMS]
        if trail:
            items = []
            for step in trail:
                url = self._safe_url(step.get('url'), base_url)
                title = _clip(step.get('title') or url or '')
                stamp = _clip(step.get('time'), 40)
                items.append(Markup('%s <a href="%s">%s</a>') % (stamp, url, title) if url else f"{stamp} {title}")
            parts.append(Markup('<h4>%s</h4>') % _("Pages visited"))
            parts.append(self._html_list(items))

        # Reporter and environment
        env_items = [
            _("User: %(name)s (%(login)s, id %(id)s)", name=user.name, login=user.login, id=user.id),
            _("Current company: %s", self.env.company.name),
            _("Allowed companies: %s", ', '.join(self.env.companies.mapped('name'))),
            _("Language / time zone: %(lang)s / %(tz)s", lang=user.lang or '-', tz=user.tz or '-'),
        ]
        client = ctx.get('client') or {}
        if isinstance(client, dict):
            if client.get('time'):
                env_items.append(_("Reported at (user's clock): %s", _clip(client['time'], 60)))
            if client.get('user_agent'):
                env_items.append(_("Browser: %s", _clip(client['user_agent'], 400)))
            if client.get('screen'):
                env_items.append(_("Screen / window: %(screen)s / %(window)s",
                                   screen=_clip(client.get('screen'), 40), window=_clip(client.get('viewport'), 40)))
            if client.get('debug'):
                env_items.append(_("Debug mode: %s", _clip(client['debug'], 40)))
        if ctx.get('server_version'):
            env_items.append(_("Odoo version: %s", _clip(ctx['server_version'], 60)))
        parts.append(Markup('<h4>%s</h4>') % _("Reporter and environment"))
        parts.append(self._html_list(env_items))
        return Markup().join(parts)

    # ------------------------------------------------------------------
    # Attachments
    # ------------------------------------------------------------------
    @api.model
    def _decode_attachments(self, files):
        if not files:
            return []
        if not isinstance(files, list):
            raise UserError(_("Invalid attachments."))
        if len(files) > MAX_ATTACHMENTS:
            raise UserError(_("You can attach at most %s files.", MAX_ATTACHMENTS))
        decoded = []
        for item in files:
            if not isinstance(item, dict) or not item.get('data'):
                continue
            try:
                raw = base64.b64decode(item['data'], validate=True)
            except (binascii.Error, ValueError, TypeError):
                raise UserError(_("The file %s could not be read.", _clip(item.get('name'), 120)))
            if len(raw) > MAX_ATTACHMENT_BYTES:
                raise UserError(_("The file %(name)s is larger than %(size)s MB.",
                                  name=_clip(item.get('name'), 120), size=MAX_ATTACHMENT_BYTES // (1024 * 1024)))
            name = re.sub(r'[\\/\x00-\x1f]', '_', _clip(item.get('name') or 'file', 120)) or 'file'
            mimetype = guess_mimetype(raw, default='application/octet-stream')
            if UNSAFE_MIMETYPE.search(mimetype):
                mimetype = 'text/plain'
            decoded.append({'name': name, 'raw': raw, 'mimetype': mimetype})
        return decoded

    # ------------------------------------------------------------------
    # Request type tag and CC
    # ------------------------------------------------------------------
    @api.model
    def _get_request_tag(self, request_type, tag_model='helpdesk.tag'):
        name = REQUEST_TYPES[request_type]
        # sudo: reporters cannot read or create Helpdesk (or Project) tags.
        Tag = self.env[tag_model].sudo()
        tag = Tag.search([('name', '=ilike', name)], limit=1)
        return tag or Tag.create({'name': name})

    @api.model
    def _get_cc_users(self, user_ids):
        if not user_ids:
            return self.env['res.users']
        if not isinstance(user_ids, list) or len(user_ids) > MAX_CC:
            raise UserError(_("You can copy at most %s people on a request.", MAX_CC))
        ids = set()
        for value in user_ids:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                raise UserError(_("Invalid CC list."))
        # Only active internal users can be copied (the picker offers the same list).
        users = self.env['res.users'].sudo().browse(ids).exists()
        return users.filtered(lambda u: u.active and not u.share and u != self.env.user)

    # ------------------------------------------------------------------
    # Submit
    # ------------------------------------------------------------------
    @api.model
    def submit(self, payload):
        self._check_reporter()
        if not isinstance(payload, dict):
            raise UserError(_("Invalid support request."))
        team = self._get_support_team()
        project = self._get_support_project()
        if not team and not project:
            raise UserError(_("Internal support is not set up yet. Ask your administrator to choose a Helpdesk team "
                              "or a project in Settings > General Settings > Internal Support."))
        subject = _clip(payload.get('subject'), MAX_SUBJECT)
        if not subject:
            raise UserError(_("Please enter a subject."))
        text = (payload.get('description') or '').strip()[:20000]
        request_type = payload.get('request_type') or 'issue'
        if request_type not in REQUEST_TYPES:
            request_type = 'issue'
        cc_users = self._get_cc_users(payload.get('cc_user_ids'))
        priority = str(payload.get('priority') or '0')
        if priority not in PRIORITIES:
            priority = '0'
        ctx = payload.get('context') if payload.get('include_context', True) else {}
        if not isinstance(ctx, dict):
            ctx = {}
        context_json = json.dumps(ctx, indent=2, ensure_ascii=False, default=str) if ctx else ''
        if len(context_json.encode()) > MAX_CONTEXT_BYTES:
            raise UserError(_("The technical details are too large to send. Untick 'Include technical details' and try again."))
        files = self._decode_attachments(payload.get('attachments'))

        summary = self._record_summary(ctx.get('model'), ctx.get('res_id')) if ctx else {}
        base_url = (team or project).get_base_url()
        description = self._build_description(text, ctx, summary, base_url, request_type, cc_users)

        result = {'id': False, 'ref': False, 'team_name': False, 'task_id': False, 'project_name': False}
        # Ticket and task are independent: each is created only when its destination is set in Settings.
        if team:
            ticket = self._create_ticket(team, subject, description, priority, request_type, cc_users)
            self._notify_cc(ticket, cc_users, request_type, subject, text)
            self._attach_files(ticket, files, context_json)
            ref = ticket.ticket_ref if 'ticket_ref' in ticket._fields and ticket.ticket_ref else ticket.id
            result.update(id=ticket.id, ref=str(ref), team_name=team.name)
        if project:
            task = self._create_task(project, subject, description, priority, request_type)
            if team:
                # Already notified once on the ticket: only follow the task.
                task.message_subscribe(partner_ids=cc_users.partner_id.ids)
            else:
                self._notify_cc(task, cc_users, request_type, subject, text)
            self._attach_files(task, files, context_json)
            result.update(task_id=task.id, project_name=project.name)
        _logger.info("Internal support request (%s) by user %s: ticket %s, task %s",
                     request_type, self.env.user.id, result['id'], result['task_id'])
        return result

    @api.model
    def _create_ticket(self, team, subject, description, priority, request_type, cc_users):
        tag = self._get_request_tag(request_type)
        # sudo: reporters have no Helpdesk rights by design, the ticket only goes to the team set in Settings.
        Ticket = self.env['helpdesk.ticket'].sudo().with_company(team.company_id or self.env.company)
        vals = {
            'name': subject,
            'team_id': team.id,
            'description': description,
            'partner_id': self.env.user.partner_id.id,
            'priority': priority,
            'email_cc': ', '.join(p.email_formatted for p in cc_users.partner_id if p.email),
            'tag_ids': [(4, tag.id)] if tag else False,
        }
        return Ticket.create({key: value for key, value in vals.items() if key in Ticket._fields and value is not False})

    @api.model
    def _notify_cc(self, record, cc_users, request_type, subject, text):
        if not cc_users:
            return
        # Followers get the team's replies; the note below tells them they were copied.
        record.message_subscribe(partner_ids=cc_users.partner_id.ids)
        note = Markup('<p>%s</p>') % _(
            "%(user)s copied you on this %(type)s request: %(subject)s",
            user=self.env.user.name, type=self._request_type_label(request_type).lower(), subject=subject)
        if text:
            note += Markup('<blockquote>%s</blockquote>') % Markup('<br/>').join(
                escape(line) for line in text[:3000].splitlines())
        record.message_post(
            body=note,
            partner_ids=cc_users.partner_id.ids,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )

    @api.model
    def _attach_files(self, record, files, context_json):
        attachment_vals = [{
            'name': f['name'],
            'raw': f['raw'],
            'mimetype': f['mimetype'],
            'res_model': record._name,
            'res_id': record.id,
        } for f in files]
        if context_json:
            attachment_vals.append({
                'name': 'support_context.json',
                'raw': context_json.encode(),
                'mimetype': 'application/json',
                'res_model': record._name,
                'res_id': record.id,
            })
        if not attachment_vals:
            return
        # sudo: same reason as the record itself, the reporter cannot write on it.
        attachments = self.env['ir.attachment'].sudo().create(attachment_vals)
        record.message_post(
            body=_("Files sent by %s with the support request.", self.env.user.name),
            attachment_ids=attachments.ids,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )

    @api.model
    def _task_priority(self, priority):
        """Ticket priority 0-3 mapped onto whatever the task priority offers (Low/High in standard)."""
        field = self.env['project.task']._fields['priority']
        keys = [key for key, _label in field._description_selection(self.env)]
        if priority in keys:
            return priority
        return keys[-1] if priority in ('2', '3') else keys[0]

    @api.model
    def _create_task(self, project, subject, description, priority, request_type):
        # sudo: reporters may have no Project rights, the task only goes to the project set in Settings.
        Task = self.env['project.task'].sudo().with_company(project.company_id or self.env.company)
        tag = self._get_request_tag(request_type, 'project.tags')
        vals = {
            'name': subject,
            'project_id': project.id,
            'description': description,
            'priority': self._task_priority(priority),
            # Unassigned: the project team picks it up (the default would assign the reporter).
            'user_ids': [(6, 0, [])],
            'tag_ids': [(4, tag.id)] if tag else False,
        }
        return Task.create({key: value for key, value in vals.items() if key in Task._fields and value is not False})

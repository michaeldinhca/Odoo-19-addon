import base64
import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

PNG_1PX = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=')


@tagged('post_install', '-at_install', 'helpdesk_internal_support')
class TestInternalSupport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.team = cls.env['helpdesk.team'].create({'name': 'Internal IT Support'})
        cls.env['ir.config_parameter'].sudo().set_param('helpdesk_internal_support.team_id', cls.team.id)
        # Plain employee with no Helpdesk rights at all.
        cls.reporter = new_test_user(cls.env, login='hisupport_reporter', groups='base.group_user', name='Rita Reporter')
        cls.partner = cls.env['res.partner'].create({'name': 'Acme Customer'})
        cls.Support = cls.env['helpdesk.internal.support'].with_user(cls.reporter)

    def _payload(self, **overrides):
        payload = {
            'subject': 'Cannot confirm order',
            'description': 'I clicked Confirm\nand got an error <b>bold?</b>',
            'priority': '2',
            'include_context': True,
            'context': {
                'url': '/odoo/contacts/%s' % self.partner.id,
                'title': 'Acme Customer - Odoo',
                'model': 'res.partner',
                'res_id': self.partner.id,
                'view_type': 'form',
                'action': {'name': 'Contacts', 'xml_id': 'contacts.action_contacts'},
                'errors': [{
                    'time': '10:00', 'kind': 'server', 'name': 'odoo.exceptions.UserError',
                    'message': 'You cannot do that', 'model': 'sale.order', 'method': 'action_confirm',
                    'traceback': 'Traceback (most recent call last):\n  ...\nUserError: You cannot do that',
                }],
                'warnings': [{'time': '10:01', 'title': 'Invalid fields:', 'message': 'Customer'}],
                'actions': [{'time': '09:59', 'model': 'sale.order', 'method': 'action_confirm', 'ids': 'ids 7', 'failed': True}],
                'trail': [{'time': '09:58', 'url': 'javascript:alert(1)', 'title': 'Evil'}],
                'client': {'user_agent': 'TestBrowser/1.0', 'screen': '1920x1080@1', 'viewport': '1200x800'},
            },
            'attachments': [{'name': 'image.png', 'data': base64.b64encode(PNG_1PX).decode()}],
        }
        payload.update(overrides)
        return payload

    def test_reporter_cannot_create_tickets_directly(self):
        self.assertFalse(self.env['helpdesk.ticket'].with_user(self.reporter).has_access('create'))
        with self.assertRaises(AccessError):
            self.env['helpdesk.ticket'].with_user(self.reporter).create({'name': 'x', 'team_id': self.team.id})

    def test_submit_creates_ticket_with_context(self):
        result = self.Support.submit(self._payload())
        ticket = self.env['helpdesk.ticket'].browse(result['id'])
        self.assertTrue(ticket.exists())
        self.assertEqual(ticket.team_id, self.team)
        self.assertEqual(ticket.name, 'Cannot confirm order')
        self.assertEqual(ticket.partner_id, self.reporter.partner_id)
        self.assertEqual(ticket.priority, '2')
        self.assertEqual(result['team_name'], 'Internal IT Support')
        description = str(ticket.description)
        self.assertIn('/odoo/res.partner/%s' % self.partner.id, description)
        self.assertIn('Acme Customer', description)
        self.assertIn('You cannot do that', description)
        self.assertIn('sale.order.action_confirm', description)
        self.assertIn('Invalid fields:', description)
        self.assertIn('Rita Reporter', description)
        self.assertIn('TestBrowser/1.0', description)
        # user text is escaped, never rendered as HTML
        self.assertNotIn('<b>bold?</b>', description)
        self.assertNotIn('javascript:', description)

        attachments = self.env['ir.attachment'].search([('res_model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket.id)])
        self.assertEqual(sorted(attachments.mapped('name')), ['image.png', 'support_context.json'])
        image = attachments.filtered(lambda a: a.name == 'image.png')
        self.assertEqual(image.mimetype, 'image/png')
        context_file = attachments.filtered(lambda a: a.name == 'support_context.json')
        self.assertEqual(json.loads(context_file.raw)['errors'][0]['method'], 'action_confirm')
        self.assertTrue(ticket.message_ids.filtered(lambda m: image in m.attachment_ids))

    def test_without_context(self):
        result = self.Support.submit(self._payload(include_context=False, attachments=[]))
        ticket = self.env['helpdesk.ticket'].browse(result['id'])
        description = str(ticket.description)
        self.assertNotIn('You cannot do that', description)
        self.assertIn('Rita Reporter', description)
        attachments = self.env['ir.attachment'].search([('res_model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket.id)])
        self.assertFalse(attachments)

    def test_unsafe_file_stored_as_text(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        result = self.Support.submit(self._payload(
            include_context=False,
            attachments=[{'name': 'x.svg', 'data': base64.b64encode(svg).decode()}]))
        attachment = self.env['ir.attachment'].search([('res_model', '=', 'helpdesk.ticket'), ('res_id', '=', result['id'])])
        self.assertEqual(attachment.mimetype, 'text/plain')

    def test_prepare(self):
        data = self.Support.prepare('res.partner', self.partner.id)
        self.assertEqual(data['team_name'], 'Internal IT Support')
        self.assertEqual(data['record']['display_name'], 'Acme Customer')
        self.assertEqual(data['record']['model'], 'res.partner')
        # unknown model or junk ids are ignored, not errors
        self.assertEqual(self.Support.prepare('no.such.model', 1)['record'], {})
        self.assertEqual(self.Support.prepare('res.partner', 'abc')['record'], {})

    def test_prepare_record_without_access(self):
        param = self.env['ir.config_parameter'].sudo().search([], limit=1)
        data = self.Support.prepare('ir.config_parameter', param.id)
        self.assertTrue(data['record'].get('no_access'))
        self.assertFalse(data['record']['display_name'])

    def test_nothing_configured(self):
        self.env['ir.config_parameter'].sudo().set_param('helpdesk_internal_support.team_id', False)
        with self.assertRaises(UserError):
            self.Support.submit(self._payload())
        self.assertFalse(self.Support.prepare()['team_name'])

    def test_subject_required(self):
        with self.assertRaises(UserError):
            self.Support.submit(self._payload(subject='   '))

    def test_bad_attachment(self):
        with self.assertRaises(UserError):
            self.Support.submit(self._payload(attachments=[{'name': 'a.png', 'data': 'not base64!!'}]))
        with self.assertRaises(UserError):
            self.Support.submit(self._payload(attachments=[{'name': 'a', 'data': 'QQ=='}] * 11))

    def test_portal_user_refused(self):
        portal = new_test_user(self.env, login='hisupport_portal', groups='base.group_portal')
        with self.assertRaises(AccessError):
            self.env['helpdesk.internal.support'].with_user(portal).submit(self._payload())

    def test_request_type_tag_and_cc(self):
        colleague = new_test_user(self.env, login='hisupport_cc', groups='base.group_user',
                                  name='Carl Colleague', email='carl@example.com')
        portal = new_test_user(self.env, login='hisupport_cc_portal', groups='base.group_portal', name='Pat Portal')
        result = self.Support.submit(self._payload(
            request_type='enhancement',
            cc_user_ids=[colleague.id, portal.id, self.reporter.id],
            subject='Add a delivery date column',
        ))
        ticket = self.env['helpdesk.ticket'].browse(result['id'])
        self.assertEqual(ticket.tag_ids.mapped('name'), ['Enhancement'])
        self.assertIn('Request type:', ticket.description)
        self.assertIn('Enhancement', ticket.description)
        self.assertIn('Carl Colleague', ticket.description)
        # Only internal colleagues are copied: not portal users, not the reporter.
        self.assertIn(colleague.partner_id, ticket.message_partner_ids)
        self.assertNotIn(portal.partner_id, ticket.message_partner_ids)
        self.assertIn('carl@example.com', ticket.email_cc)
        note = ticket.message_ids.filtered(lambda m: colleague.partner_id in m.partner_ids)
        self.assertTrue(note, "the CC colleague is notified")
        # A second request of the same type reuses the tag.
        result2 = self.Support.submit(self._payload(request_type='enhancement'))
        self.assertEqual(self.env['helpdesk.ticket'].browse(result2['id']).tag_ids, ticket.tag_ids)

    def test_unknown_request_type_falls_back_to_issue(self):
        result = self.Support.submit(self._payload(request_type='hack'))
        self.assertEqual(self.env['helpdesk.ticket'].browse(result['id']).tag_ids.mapped('name'), ['Issue'])

    def test_bad_cc_list(self):
        with self.assertRaises(UserError):
            self.Support.submit(self._payload(cc_user_ids=['x']))
        with self.assertRaises(UserError):
            self.Support.submit(self._payload(cc_user_ids=list(range(1, 30))))

    def test_no_project_means_ticket_only(self):
        result = self.Support.submit(self._payload())
        self.assertFalse(result['task_id'])
        self.assertFalse(self.Support.prepare()['project_name'])

    def test_team_and_project_create_separate_records(self):
        project = self.env['project.project'].create({'name': 'Internal Requests'})
        self.env['ir.config_parameter'].sudo().set_param('helpdesk_internal_support.project_id', project.id)
        colleague = new_test_user(self.env, login='hisupport_task_cc', groups='base.group_user', name='Tina Teammate')
        self.assertEqual(self.Support.prepare()['project_name'], 'Internal Requests')

        result = self.Support.submit(self._payload(request_type='data', priority='3', cc_user_ids=[colleague.id]))
        self.assertEqual(result['project_name'], 'Internal Requests')
        ticket = self.env['helpdesk.ticket'].browse(result['id'])
        task = self.env['project.task'].browse(result['task_id'])
        self.assertEqual(task.project_id, project)
        self.assertEqual(task.name, ticket.name)
        self.assertFalse(task.user_ids, "the task is left unassigned, not given to the reporter")
        self.assertEqual(task.priority, self.env['helpdesk.internal.support']._task_priority('3'))
        self.assertNotEqual(task.priority, '0', "an urgent request stays high priority on the task")
        self.assertEqual(task.tag_ids.mapped('name'), ['Data Update'])
        self.assertIn('You cannot do that', str(task.description))
        self.assertIn(colleague.partner_id, task.message_partner_ids)
        task_files = self.env['ir.attachment'].search([('res_model', '=', 'project.task'), ('res_id', '=', task.id)])
        self.assertEqual(sorted(task_files.mapped('name')), ['image.png', 'support_context.json'])
        # Separate records: neither one links to the other.
        self.assertNotIn('/odoo/helpdesk.ticket/%s' % ticket.id, str(task.description))
        self.assertFalse(ticket.message_ids.filtered(lambda m: '/odoo/project.task/%s' % task.id in str(m.body)))

    def test_project_only_creates_task_only(self):
        project = self.env['project.project'].create({'name': 'Internal Requests'})
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('helpdesk_internal_support.team_id', False)
        params.set_param('helpdesk_internal_support.project_id', project.id)
        colleague = new_test_user(self.env, login='hisupport_task_only_cc', groups='base.group_user', name='Tom Teammate')
        data = self.Support.prepare()
        self.assertFalse(data['team_name'])
        self.assertEqual(data['project_name'], 'Internal Requests')

        tickets_before = self.env['helpdesk.ticket'].search_count([])
        result = self.Support.submit(self._payload(cc_user_ids=[colleague.id]))
        self.assertEqual(self.env['helpdesk.ticket'].search_count([]), tickets_before)
        self.assertFalse(result['id'])
        self.assertFalse(result['team_name'])
        task = self.env['project.task'].browse(result['task_id'])
        self.assertEqual(task.project_id, project)
        self.assertIn(colleague.partner_id, task.message_partner_ids)
        self.assertTrue(task.message_ids.filtered(lambda m: colleague.partner_id in m.partner_ids),
                        "CC users are notified on the task when there is no ticket")

    def test_archived_project_is_ignored(self):
        project = self.env['project.project'].create({'name': 'Old Requests', 'active': False})
        self.env['ir.config_parameter'].sudo().set_param('helpdesk_internal_support.project_id', project.id)
        self.assertFalse(self.Support.submit(self._payload())['task_id'])

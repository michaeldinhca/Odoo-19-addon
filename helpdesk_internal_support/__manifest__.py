{
    'name': 'Helpdesk Internal Support Button',
    'version': '19.0.1.2.0',
    'category': 'Services/Helpdesk',
    'summary': 'Systray button that lets any internal user send a support ticket with the page, record and recent errors attached',
    'description': """
Helpdesk Internal Support Button
================================

Adds a support icon to the top bar (left of the chat icon). Clicking it opens a
pop-up that is already filled in with what the support team needs:

* the page and record the user is on (e.g. the Sales Order or Purchase Order),
  with a short summary of that record and a direct link,
* recent server errors, invalid operations and warnings, with tracebacks,
* the last actions the user ran (buttons, saves) and the pages they visited,
* user, company, language, time zone and browser details.

The user adds a description and can paste screenshots (Ctrl+V), drag and drop
files, or capture the screen straight from the pop-up. Ctrl+click (or middle
click) on the icon, or "Open in new tab" in the pop-up, opens the same pop-up
in a new browser tab so the current page stays untouched.

Settings choose where requests go: a Helpdesk team (creates a ticket), a
project (creates a task), or both (a ticket and a task, created separately,
each with the same details and files). Reporters do not need any Helpdesk or
Project access rights.

This module depends on an Enterprise-licensed app and is therefore
distributed under the Odoo Enterprise Edition License.
""",
    'author': 'NGYN Solutions Inc.',
    'website': 'https://ngynsolutions.com',
    'depends': ['base_setup', 'mail', 'helpdesk', 'project'],
    'data': [
        'views/res_config_settings_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'helpdesk_internal_support/static/src/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'OEEL-1',
}

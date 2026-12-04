from odoo import http
from odoo.http import request


class InternalSupportController(http.Controller):

    @http.route('/helpdesk_internal_support/prepare', type='jsonrpc', auth='user', readonly=True)
    def prepare(self, model=None, res_id=None, **kwargs):
        return request.env['helpdesk.internal.support'].prepare(model, res_id)

    @http.route('/helpdesk_internal_support/submit', type='jsonrpc', auth='user')
    def submit(self, **payload):
        return request.env['helpdesk.internal.support'].submit(payload)

from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    internal_support_team_id = fields.Many2one(
        'helpdesk.team',
        string='Internal Support Team',
        config_parameter='helpdesk_internal_support.team_id',
        help="Helpdesk team that receives the tickets sent with the support button in the top bar.",
    )

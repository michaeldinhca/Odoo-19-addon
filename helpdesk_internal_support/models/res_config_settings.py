from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    internal_support_team_id = fields.Many2one(
        'helpdesk.team',
        string='Internal Support Team',
        config_parameter='helpdesk_internal_support.team_id',
        help="When set, every request sent with the support button in the top bar creates a ticket in this team.",
    )
    internal_support_project_id = fields.Many2one(
        'project.project',
        string='Internal Support Project',
        config_parameter='helpdesk_internal_support.project_id',
        help="When set, every request creates a task in this project (separate from any ticket).",
    )

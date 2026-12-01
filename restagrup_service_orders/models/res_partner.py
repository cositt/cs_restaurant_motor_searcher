# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    is_agency = fields.Boolean(
        string='Es agencia', index=True, default=False, copy=False,
        help='Empresas que nos piden grupos. Solo ellas (y sus personas de contacto) salen como contacto del '
             'presupuesto. Un restaurante no puede ser agencia.',
    )
    # Ficha de agencia como la del CRM de Restagrup (notas de Conchita 05/11): datos adicionales.
    agency_trade_name = fields.Char(string='Nombre comercial')
    restagrup_origin_id = fields.Many2one(
        'restagrup.agency.origin', string='Origen', ondelete='restrict', tracking=True,
        help='Canal por el que llegó la agencia: campaña de teléfono de un comercial, la web, Instagram…')
    agency_payment_mode = fields.Selection(
        [('prepago', 'Prepago'), ('credito', 'Crédito')], string='Forma de pago', default='prepago',
        help='Prepago: paga antes del servicio para recibir el bono. Crédito: se le factura después.',
    )

    restaurant_purchase_order_ids = fields.One2many(
        'purchase.order', 'partner_id', string='Hojas de servicio (pedidos de compra)',
    )
    menu_ids = fields.One2many(
        'product.template', 'restaurant_id', string='Menús',
        help='Menús de este restaurante: productos de servicio con su precio de venta.',
    )
    restaurant_worked_with = fields.Boolean(
        string='Ya hemos trabajado con este restaurante', compute='_compute_restaurant_worked_with',
        help='Se marca solo cuando existe al menos una hoja de servicio real (pedido'
             ' de compra) con este restaurante -- nunca solo por haberlo elegido.',
    )

    @api.depends('restaurant_purchase_order_ids.state')
    def _compute_restaurant_worked_with(self):
        for partner in self:
            partner.restaurant_worked_with = bool(
                partner.sudo().restaurant_purchase_order_ids.filtered(lambda po: po.state != 'cancel')
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('is_restaurant'):
                vals['is_agency'] = False
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('is_restaurant'):
            vals = dict(vals, is_agency=False)
        elif vals.get('is_agency'):
            # no se puede ser las dos cosas: los restaurantes que ya lo son se quedan sin la casilla
            restaurants = self.filtered('is_restaurant')
            if restaurants:
                super(ResPartner, restaurants).write(dict(vals, is_agency=False))
                self -= restaurants
        return super().write(vals) if self else True

    @api.model
    def _restagrup_mark_existing_agencies(self):
        """Migración: las agencias que ya había eran, por la regla antigua del menú, las empresas que no son
        restaurantes ni nuestra propia compañía."""
        own = self.env['res.company'].sudo().search([]).partner_id
        partners = self.sudo().with_context(active_test=False).search([
            ('is_company', '=', True), ('is_restaurant', '=', False), ('is_agency', '=', False),
            ('id', 'not in', own.ids)])
        partners.write({'is_agency': True})
        return len(partners)

    @api.model
    def restagrup_action_agencies(self):
        """Menú «Agencias»: las fichas marcadas «Es agencia» (reunión 01/12)."""
        return {
            'type': 'ir.actions.act_window',
            'name': _('Agencias'),
            'res_model': 'res.partner',
            'view_mode': 'list,form',
            'views': [(self.env.ref('restagrup_service_orders.view_partner_agency_list').id, 'list'),
                      (self.env.ref('restagrup_service_orders.view_partner_agency_form').id, 'form')],
            'domain': [('is_agency', '=', True)],
            'context': {'default_is_company': True, 'default_company_type': 'company', 'default_is_agency': True},
            'help': _('<p class="o_view_nocontent_smiling_face">Todavía no hay agencias</p>'
                      '<p>Aquí están las agencias con sus datos de facturación y sus contactos.</p>'),
        }


class RestagrupAgencyOrigin(models.Model):
    """Canal de captación de una agencia (ronda de ajustes 09/11): Rubén, MA, Erika, Amelia, Instagram, Web…"""
    _name = 'restagrup.agency.origin'
    _description = 'Origen de la agencia'
    _order = 'sequence, name'

    name = fields.Char(string='Origen', required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

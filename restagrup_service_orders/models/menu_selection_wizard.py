# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MenuSelectionWizard(models.TransientModel):
    _name = 'restagrup.menu.selection.wizard'
    _description = 'Elegir menús del restaurante para el presupuesto de venta'

    search_id = fields.Many2one('restagrup.restaurant.search', required=True, ondelete='cascade')
    restaurant_id = fields.Many2one(
        'res.partner', string='Restaurante', related='search_id.chosen_line_id.partner_id',
    )
    line_ids = fields.One2many('restagrup.menu.selection.wizard.line', 'wizard_id', string='Menús')

    def action_confirm(self):
        self.ensure_one()
        chosen = self.line_ids.filtered('selected')
        if not chosen:
            raise UserError(_('Marca al menos un menú para el presupuesto.'))
        if any(line.quantity <= 0 for line in chosen):
            raise UserError(_('La cantidad de cada menú marcado debe ser mayor que cero.'))
        selection = [(line.product_tmpl_id.product_variant_id, line.quantity) for line in chosen]
        self.search_id._create_sale_order_from_menus(selection)
        return self.search_id._action_view_sale_order()


class MenuSelectionWizardLine(models.TransientModel):
    _name = 'restagrup.menu.selection.wizard.line'
    _description = 'Línea del asistente de menús'

    wizard_id = fields.Many2one('restagrup.menu.selection.wizard', required=True, ondelete='cascade')
    product_tmpl_id = fields.Many2one('product.template', string='Menú', required=True)
    restaurant_price = fields.Float(related='product_tmpl_id.standard_price', string='Precio del restaurante (€)')
    client_price = fields.Float(related='product_tmpl_id.restagrup_client_price', string='Precio al cliente (€)')
    restaurant_price_local = fields.Char(
        string='Restaurante (su moneda)', compute='_compute_prices_local',
        help='El precio del restaurante en su moneda, con su símbolo. Vacío si cobra en euros.')
    client_price_local = fields.Char(
        string='Cliente (su moneda)', compute='_compute_prices_local',
        help='El precio al cliente en la moneda del restaurante. Vacío si cobra en euros.')
    selected = fields.Boolean(string='Incluir', default=False)

    @api.depends('product_tmpl_id', 'restaurant_price', 'client_price')
    def _compute_prices_local(self):
        for line in self:
            restaurant = line.product_tmpl_id.restaurant_id
            line.restaurant_price_local = restaurant.restagrup_local_price_text(line.restaurant_price) if restaurant else ''
            line.client_price_local = restaurant.restagrup_local_price_text(line.client_price) if restaurant else ''
    quantity = fields.Float(string='Cantidad', default=1.0)

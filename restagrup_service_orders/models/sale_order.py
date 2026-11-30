# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import datetime, time

import pytz

from odoo import _, api, fields, models

DEFAULT_TZ = 'Europe/Madrid'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    restaurant_po_ids = fields.One2many(
        'purchase.order', 'restagrup_sale_order_id', string='Hojas de servicio',
    )
    restaurant_po_count = fields.Integer(compute='_compute_restaurant_po_count')
    restaurant_changes_pending = fields.Boolean(compute='_compute_restaurant_changes_pending')
    restagrup_confirmed_count = fields.Integer(
        string='Restaurantes confirmados', compute='_compute_restagrup_confirmation',
        help='Hojas de servicio (no canceladas) cuyo restaurante ya aceptó.',
    )
    restagrup_pending_count = fields.Integer(
        string='Restaurantes sin confirmar', compute='_compute_restagrup_confirmation',
        help='Hojas de servicio (no canceladas) que aún no han sido aceptadas.',
    )
    restagrup_confirmation_summary = fields.Char(
        string='Confirmaciones', compute='_compute_restagrup_confirmation',
        help='"confirmados/total", vacío si el pedido no tiene hojas de servicio.',
    )

    restagrup_show_margin = fields.Boolean(
        string='Mostrar margen al cliente', default=False, copy=False,
        help='Apagado: el cliente solo ve los precios. Encendido: el presupuesto y el portal añaden bajo'
             ' los totales una nota "Incluye gestión Restagrup" con el importe del margen. El coste del'
             ' restaurante nunca se muestra.',
    )
    restagrup_cost_total = fields.Float(
        string='Coste restaurantes (€)', compute='_compute_restagrup_margin_totals', digits='Product Price',
    )
    restagrup_margin_total = fields.Float(
        string='Margen Restagrup (€)', compute='_compute_restagrup_margin_totals', digits='Product Price',
    )
    restagrup_margin_percent = fields.Float(
        string='Margen Restagrup (%)', compute='_compute_restagrup_margin_totals', digits=(16, 2),
    )

    @api.depends(
        'order_line.restagrup_unit_cost', 'order_line.product_uom_qty',
        'order_line.price_subtotal', 'order_line.display_type',
    )
    def _compute_restagrup_margin_totals(self):
        for order in self:
            lines = order.order_line.filtered(lambda l: not l.display_type and l.restagrup_unit_cost)
            cost = sum(l.restagrup_unit_cost * l.product_uom_qty for l in lines)
            margin = sum(l.restagrup_margin_amount for l in lines)
            order.restagrup_cost_total = cost
            order.restagrup_margin_total = margin
            order.restagrup_margin_percent = round(margin / cost * 100, 2) if cost else 0.0

    restagrup_first_order_id = fields.Many2one(
        'sale.order', string='Primer presupuesto del grupo', compute='_compute_restagrup_additional',
    )
    restagrup_is_additional = fields.Boolean(
        string='Presupuesto adicional', compute='_compute_restagrup_additional',
        help='El grupo ya tenía un presupuesto anterior (no cancelado) cuando se creó este.',
    )

    @api.depends('opportunity_id.order_ids.state')
    def _compute_restagrup_additional(self):
        for order in self:
            own_id = order._origin.id
            earlier = order.opportunity_id.sudo().order_ids.filtered(
                lambda o: own_id and o.id < own_id and o.state != 'cancel'
            ).sorted('id')[:1]
            order.restagrup_first_order_id = earlier
            order.restagrup_is_additional = bool(earlier)

    @api.depends('restaurant_po_ids')
    def _compute_restaurant_po_count(self):
        for order in self:
            order.restaurant_po_count = len(order.sudo().restaurant_po_ids)

    @api.depends('restaurant_po_ids.restagrup_needs_resend')
    def _compute_restaurant_changes_pending(self):
        for order in self:
            order.restaurant_changes_pending = bool(
                order.sudo().restaurant_po_ids.filtered('restagrup_needs_resend')
            )

    @api.depends('restaurant_po_ids.state', 'restaurant_po_ids.restagrup_response_state')
    def _compute_restagrup_confirmation(self):
        for order in self:
            active_pos = order.sudo().restaurant_po_ids.filtered(lambda po: po.state != 'cancel')
            confirmed = len(active_pos.filtered(lambda po: po.restagrup_response_state == 'accepted'))
            order.restagrup_confirmed_count = confirmed
            order.restagrup_pending_count = len(active_pos) - confirmed
            order.restagrup_confirmation_summary = (
                '%s/%s' % (confirmed, len(active_pos)) if active_pos else False
            )

    def action_confirm(self):
        res = super().action_confirm()
        for order in self:
            order._sync_restaurant_purchase_orders()
            signed = _(' (firmado por %s)') % order.signed_by if order.signed_by else ''
            order._restagrup_log_on_searches(_('Presupuesto de venta %(name)s confirmado%(signed)s.') % {
                'name': order.name, 'signed': signed,
            })
            order._restagrup_advance_group_to_file()
        return res

    def _restagrup_advance_group_to_file(self):
        """Confirmado el presupuesto de venta (firma de la agencia o a mano), el grupo pasa a Expediente."""
        self.ensure_one()
        searches = self.env['restagrup.restaurant.search'].search([('sale_order_id', '=', self.id)])
        (self.opportunity_id | searches.lead_id)._restagrup_advance_to('expediente')

    def _restagrup_log_on_searches(self, body):
        """Refleja un suceso del presupuesto en el chatter de la búsqueda de origen."""
        searches = self.env['restagrup.restaurant.search'].search([('sale_order_id', 'in', self.ids)])
        searches.message_post_if_exists(body)

    def _restagrup_log_on_searches_and_lead(self, body):
        """Como _restagrup_log_on_searches, y también en el lead si ninguna búsqueda lo ha anotado ya allí
        (hallazgo 12/11: la nota salía dos veces en el chatter del lead)."""
        self._restagrup_log_on_searches(body)
        searches = self.env['restagrup.restaurant.search'].search([('sale_order_id', 'in', self.ids)])
        leads = self.opportunity_id - searches.lead_id
        for lead in leads:
            lead.message_post(body=body)

    def _action_cancel(self):
        """Cancelar el pedido cancela también sus hojas de servicio (hallazgo 12/11): si no, el restaurante
        seguía con una hoja viva de un grupo que ya no sale. sudo: quien cancela puede no tener permisos de
        Compras."""
        sheets = self.sudo().restaurant_po_ids.filtered(lambda po: po.state != 'cancel')
        sheets.button_cancel()
        return super()._action_cancel()

    def _sync_restaurant_purchase_orders(self):
        # Las hojas de servicio las genera el sistema: quien confirma el presupuesto puede ser
        # un comercial sin permisos de Compras, así que todo lo que toca purchase.order va con sudo.
        """Genera una hoja de servicio (purchase.order) por cada restaurante nuevo
        en las líneas de este presupuesto, y añade a las hojas ya existentes las
        líneas nuevas que aparezcan para un restaurante que ya tenía una."""
        self.ensure_one()
        lines_by_restaurant = defaultdict(lambda: self.env['sale.order.line'])
        for line in self.order_line:
            if line.restaurant_id and not line.display_type:
                lines_by_restaurant[line.restaurant_id] |= line

        po_by_restaurant = {po.partner_id: po for po in self.sudo().restaurant_po_ids}
        for restaurant, lines in lines_by_restaurant.items():
            po = po_by_restaurant.get(restaurant)
            if not po:
                self.env['purchase.order'].sudo().create({
                    'partner_id': restaurant.id,
                    'origin': self.name,
                    'restagrup_sale_order_id': self.id,
                    'order_line': [
                        (0, 0, self._prepare_restaurant_po_line_vals(line)) for line in lines
                    ],
                })
                continue
            tracked_ids = set(po.order_line.restagrup_sale_line_id.ids)
            new_lines = lines.filtered(lambda l: l.id not in tracked_ids)
            if new_lines:
                po.write({
                    'order_line': [
                        (0, 0, self._prepare_restaurant_po_line_vals(line)) for line in new_lines
                    ],
                })

    def _restagrup_restaurant_cost(self, sale_line):
        """Precio que cobra el restaurante (lo que lleva su hoja de servicio): nunca el precio al
        cliente, para no enseñarle el margen de Restagrup. Menú -> su coste; petición sin menús ->
        el importe del presupuesto que dio el restaurante; línea manual -> el precio de la línea.
        Si la línea ya lleva su coste (repartido a partir del importe cotizado), es ese."""
        if sale_line.restagrup_unit_cost:
            return sale_line.restagrup_unit_cost
        product = sale_line.product_id
        if product.restaurant_id and product.standard_price:
            return product.standard_price
        quote = sale_line.restagrup_search_line_id.quote_amount
        return quote or sale_line.price_unit

    def _restagrup_tz(self):
        """Zona de las horas de servicio: la de quien trabaja o, en los crons, la de Madrid."""
        return pytz.timezone(self.env.context.get('tz') or self.env.user.tz or DEFAULT_TZ)

    @staticmethod
    def _restagrup_local_service_datetime(sale_line):
        """Fecha y hora local del servicio, sin zona (False si la línea no tiene fecha)."""
        if not sale_line.service_date:
            return False
        minutes = int(round((sale_line.service_hour or 0.0) * 60))
        return datetime.combine(sale_line.service_date, time(minutes // 60 % 24, minutes % 60))

    def _restagrup_planned_datetime(self, sale_line):
        """Fecha y hora del servicio en UTC, como guarda Odoo los datetime (False si la línea no tiene fecha)."""
        local = self._restagrup_local_service_datetime(sale_line)
        if not local:
            return False
        return self._restagrup_tz().localize(local).astimezone(pytz.utc).replace(tzinfo=None)

    def _restagrup_to_local(self, value):
        """Datetime guardado (UTC, sin zona) -> hora local sin zona."""
        return pytz.utc.localize(value).astimezone(self._restagrup_tz()).replace(tzinfo=None)

    def _prepare_restaurant_po_line_vals(self, sale_line):
        planned = self._restagrup_planned_datetime(sale_line)
        return {
            'product_id': sale_line.product_id.id,
            'name': sale_line._restagrup_sheet_line_name(),
            'product_qty': sale_line._restagrup_restaurant_qty(),
            'product_uom_id': sale_line.product_uom_id.id,
            'price_unit': self._restagrup_restaurant_cost(sale_line),
            'date_planned': planned or fields.Datetime.now(),
            'restagrup_sale_line_id': sale_line.id,
        }

    def action_send_restaurant_orders(self):
        for order in self:
            order._sync_restaurant_purchase_orders()
            draft_pos = order.sudo().restaurant_po_ids.filtered(lambda po: po.state == 'draft')
            for po in draft_pos:
                if not po._restagrup_post_service_sheet():
                    order._restagrup_log_on_searches(
                        _('Hoja de servicio sin enviar: %s no tiene email.') % po.partner_id.name)
                    continue
                po.write({'state': 'sent'})
                order._restagrup_log_on_searches(
                    _('Hoja de servicio enviada a %s.') % po.partner_id.name
                )

    def _restagrup_send_updated_proforma(self, agency_changes=None):
        """Tras reenviar cambios a los restaurantes, la agencia recibe también el
        presupuesto actualizado desde el mismo botón, con el resumen de qué cambió en cada restaurante
        (`agency_changes`: lista de (restaurante, [texto del cambio])). Sin email de agencia no se
        rompe el reenvío a restaurantes: se deja una nota para que alguien la avise."""
        self.ensure_one()
        template = self.env.ref('sale.email_template_edi_sale', raise_if_not_found=False)
        if not self.partner_id.email or not template:
            note = _(
                'Los cambios se reenviaron a los restaurantes, pero no se pudo avisar a la'
                ' agencia (%(agency)s): no tiene email. Avísala a mano.'
            ) % {'agency': self.partner_id.name}
            self.message_post(body=note)
            self._restagrup_log_on_searches(note)
            return
        self._restagrup_send_with_summary(template, self, self._restagrup_agency_summary(agency_changes or []))
        self.opportunity_id._restagrup_note_proforma_sent()
        note = _(
            'Presupuesto actualizado enviado a la agencia (%(email)s).'
        ) % {'email': self.partner_id.email}
        self.message_post(body=note)
        self._restagrup_log_on_searches(note)

    def message_post(self, **kwargs):
        """Enviar el presupuesto a la agencia desde «Enviar» cuenta como una proforma más (estadísticas)."""
        message = super().message_post(**kwargs)
        if self.env.context.get('mark_so_as_sent'):
            self.opportunity_id._restagrup_note_proforma_sent()
        return message

    def action_view_restaurant_pos(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('purchase.purchase_rfq')
        action['domain'] = [('id', 'in', self.restaurant_po_ids.ids)]
        action['context'] = {}
        return action

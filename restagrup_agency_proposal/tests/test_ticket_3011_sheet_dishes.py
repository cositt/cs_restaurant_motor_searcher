# -*- coding: utf-8 -*-
"""Conchita 30/11 (6, opción B): en «Pagos a restaurantes» la línea de productos lleva los platos definitivos que
eligió la agencia y no el menú entero con todas sus opciones."""
from odoo.tests.common import TransactionCase, tagged

LINE = 'restagrup.restaurant.search.line'


@tagged('post_install', '-at_install')
class TestTicket3011SheetDishes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, restagrup_skip_firewall=True))
        Partner = cls.env['res.partner']
        agency = Partner.create({'name': 'Viajes Platos', 'is_company': True, 'email': 'grupos@platos.example'})
        cls.restaurant = Partner.create({'name': 'Casa Elegida', 'is_restaurant': True, 'is_company': True,
                                         'email': 'casa@elegida.example', 'city': 'Madrid'})
        cls.menu = cls.env['restagrup.restaurant.menu'].create({
            'name': 'Menú Grupos 2027', 'partner_id': cls.restaurant.id, 'line_ids': [
                (0, 0, {'course': 'entrante', 'name': 'Lentejas'}),
                (0, 0, {'course': 'entrante', 'name': 'Ensalada mixta'}),
                (0, 0, {'course': 'principal', 'name': 'Pollo asado'}),
                (0, 0, {'course': 'principal', 'name': 'Merluza frita'})]})
        cls.lead = cls.env['crm.lead'].create({'name': 'Colegio Elegido', 'partner_id': agency.id})
        event = cls.env['restagrup.lead.event'].create({
            'lead_id': cls.lead.id, 'city': 'Madrid', 'pax': 30, 'event_date': '2026-12-15', 'event_time': 13.5,
            'event_type_id': cls.env.ref('restagrup_core.event_type_lunch').id})
        search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': cls.lead.id, 'event_id': event.id, 'city': 'Madrid', 'min_capacity': 30})
        cls.line = cls.env[LINE].create({
            'search_id': search.id, 'source': 'partner', 'name': cls.restaurant.name, 'menu_id': cls.menu.id,
            'partner_id': cls.restaurant.id, 'etiqueta': 'presupuesto_recibido', 'quote_price_pp': 15.0,
            'quote_received_date': '2026-11-09 10:00:00', 'agency_choice_notes': '- Lentejas\n- Pollo asado'})
        cls.line.action_toggle_chosen()
        cls.lead.action_pass_to_file()
        cls.order = cls.lead._restagrup_live_orders()
        cls.sheet = cls.order.sudo().restaurant_po_ids.filtered(lambda po: po.state != 'cancel')

    def test_sheet_line_shows_only_the_chosen_dishes(self):
        text = self.sheet.order_line[0].name
        self.assertIn('Platos elegidos', text)
        self.assertIn('Lentejas', text)
        self.assertIn('Pollo asado', text)
        self.assertNotIn('Ensalada mixta', text)
        self.assertNotIn('Merluza frita', text)

    def test_without_chosen_dishes_the_line_keeps_the_service_text(self):
        sale_line = self.order.order_line.filtered('restagrup_search_line_id')[:1]
        self.line.agency_choice_notes = False
        self.assertEqual(sale_line._restagrup_sheet_line_name(), sale_line.name)

    def test_sheet_without_changes_is_not_flagged_for_resend(self):
        self.assertFalse(self.sheet.order_line._restagrup_changes())

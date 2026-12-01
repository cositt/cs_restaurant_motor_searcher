# -*- coding: utf-8 -*-
"""Reunión 01/12: «Registrar» sin pasar por «Leer con IA» dejaba el precio sin menú en la ficha (en el limbo) y se
podía registrar un menú de un restaurante que aún no era contacto. Ahora Registrar guarda siempre el menú en la
ficha y, sin ficha, pregunta antes si crear el contacto."""
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRegisterMenu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        lead = cls.env['crm.lead'].create({'name': 'Grupo Registrar'})
        cls.search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Sevilla', 'min_capacity': 10})
        cls.partner = cls.env['res.partner'].create({'name': 'Rest Registrar', 'is_restaurant': True})

    def _line(self, partner=None, **vals):
        return self.env['restagrup.restaurant.search.line'].create(dict({
            'search_id': self.search.id, 'source': 'partner' if partner else 'google', 'name': 'Rest Registrar',
            'partner_id': partner.id if partner else False, 'quote_price_pp': 25.0}, **vals))

    def test_registering_a_price_without_ai_saves_a_menu_in_the_file(self):
        line = self._line(self.partner)
        line.action_register_quote()
        self.assertTrue(line.menu_id)
        self.assertEqual(line.menu_id.partner_id, self.partner)
        self.assertEqual(line.menu_id.cost_price, 25.0)
        self.assertIn(line.menu_id, self.partner.restaurant_menu_ids)

    def test_registering_keeps_the_menu_already_chosen(self):
        menu = self.env['restagrup.restaurant.menu'].create({
            'name': 'Mi menú', 'partner_id': self.partner.id, 'cost_price': 25.0})
        line = self._line(self.partner, menu_id=menu.id)
        line.action_register_quote()
        self.assertEqual(line.menu_id, menu)
        self.assertEqual(len(self.partner.restaurant_menu_ids), 1)

    def test_without_a_file_it_asks_before_creating_the_contact(self):
        line = self._line()
        action = line.with_context(restagrup_ask_contact=True).action_register_quote()
        self.assertEqual(action['res_model'], 'restagrup.add.partner.confirm')
        self.assertFalse(line.partner_id)
        self.assertNotEqual(line.etiqueta, 'presupuesto_recibido')
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertTrue(wizard.then_register)

    def test_confirming_creates_the_contact_and_registers_the_menu(self):
        line = self._line()
        wizard = self.env['restagrup.add.partner.confirm'].browse(
            line.with_context(restagrup_ask_contact=True).action_register_quote()['res_id'])
        wizard.action_confirm()
        self.assertTrue(line.partner_id)
        self.assertTrue(line.menu_id)
        self.assertEqual(line.menu_id.partner_id, line.partner_id)
        self.assertEqual(line.etiqueta, 'presupuesto_recibido')

    def test_the_ai_button_says_what_it_does(self):
        arch = self.env['restagrup.restaurant.search.line'].get_view(
            self.env.ref('restagrup_restaurants.view_restaurant_search_line_quote_form').id, 'form')['arch']
        self.assertIn('Leer y guardar el menú', arch)
        self.assertNotIn('Leer con IA: precio y menú', arch)

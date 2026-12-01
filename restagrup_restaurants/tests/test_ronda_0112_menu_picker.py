# -*- coding: utf-8 -*-
"""Ronda de ajustes 01/12 (punto 1): elegir el menú para cotizar de forma más intuitiva. En el desplegable «Menú» todos
se llamaban igual salvo el sufijo (*2, *3): ahora cada opción lleva tipo, precio y nº de platos, y al elegir se ven
los platos."""
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMenuPicker(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Mesón El Rancho', 'is_restaurant': True})
        Menu = cls.env['restagrup.restaurant.menu']
        cls.menu = Menu.create({
            'name': 'menu grupos 2026', 'partner_id': cls.partner.id, 'cost_price': 17.0, 'menu_type': 'almuerzo',
            'line_ids': [(0, 0, {'course': 'principal', 'name': 'Carrillada'}),
                         (0, 0, {'course': 'postre', 'name': 'Tarta de queso'})]})
        cls.other = Menu.create({
            'name': 'menu grupos 2026', 'partner_id': cls.partner.id, 'cost_price': 21.0})

    def test_plain_display_name_is_untouched(self):
        self.assertEqual(self.menu.display_name, 'menu grupos 2026')

    def test_detailed_display_name_tells_menus_apart(self):
        detail = self.menu.with_context(restagrup_menu_detail=True).display_name
        other = self.other.with_context(restagrup_menu_detail=True).display_name
        self.assertNotEqual(detail, other)
        for expected in ('menu grupos 2026', 'Almuerzo', '17,00', '2 platos'):
            self.assertIn(expected, detail)
        self.assertIn('21,00', other)
        self.assertNotIn('Sin definir', other)

    def test_dropdown_search_shows_the_detail(self):
        names = dict(self.env['restagrup.restaurant.menu'].with_context(restagrup_menu_detail=True).name_search(
            'menu grupos', domain=[('partner_id', '=', self.partner.id)]))
        self.assertEqual(len(names), 2)
        self.assertTrue(any('Almuerzo' in label for label in names.values()))

    def test_line_shows_the_dishes_of_the_chosen_menu(self):
        lead = self.env['crm.lead'].create({'name': 'Grupo Jerez'})
        search = self.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Jerez', 'min_capacity': 10})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': search.id, 'source': 'partner', 'name': 'Mesón El Rancho', 'partner_id': self.partner.id})
        self.assertFalse(line.menu_dishes_preview)
        line.menu_id = self.menu
        self.assertIn('Carrillada', line.menu_dishes_preview)
        self.assertIn('Tarta de queso', line.menu_dishes_preview)

    def test_quote_form_uses_the_detailed_picker(self):
        arch = self.env['restagrup.restaurant.search.line'].get_view(
            view_id=self.env.ref('restagrup_restaurants.view_restaurant_search_line_quote_form').id)['arch']
        self.assertIn('restagrup_menu_detail', arch)
        self.assertIn('menu_dishes_preview', arch)

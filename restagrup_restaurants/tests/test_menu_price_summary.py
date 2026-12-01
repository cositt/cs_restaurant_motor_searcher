# -*- coding: utf-8 -*-
"""Ticket de Conchita 24/11 (punto 5): el menú de un restaurante extranjero enseña el coste en SU moneda, con el
nombre de la moneda bien visible, y también en euros junto a la venta (ficha del menú y «ojo»)."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

FETCH = 'odoo.addons.restagrup_restaurants.models.exchange.RestagrupExchange._fetch_rates'


@tagged('post_install', '-at_install')
class TestMenuPriceSummary(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_param = cls.env['ir.config_parameter'].sudo().set_param
        set_param('restagrup.default_margin_percent', '20')
        set_param('restagrup.foreign_margin_percent', '25')
        cls.Menu = cls.env['restagrup.restaurant.menu']
        cls.env.company.country_id = cls.env.ref('base.es')
        cls.madrid = cls.env['res.partner'].create({
            'name': 'Casa Lucio Resumen', 'is_restaurant': True, 'is_company': True, 'city': 'Madrid',
            'country_id': cls.env.ref('base.es').id})
        cls.londres = cls.env['res.partner'].create({
            'name': 'Pub Londres Resumen', 'is_restaurant': True, 'is_company': True, 'city': 'Londres',
            'country_id': cls.env.ref('base.uk').id, 'restaurant_currency_code': 'GBP'})

    def _menu(self, partner, cost):
        return self.Menu.create({'name': 'Menú grupos', 'partner_id': partner.id, 'cost_price': cost})

    def test_foreign_menu_shows_local_currency_name_and_euros_without_sale(self):
        menu = self._menu(self.londres, 20.0)
        with patch(FETCH, return_value={'GBP': 0.8}):  # 1 EUR = 0.8 GBP -> 1 GBP = 1.25 EUR
            menu.action_convert_to_eur()
        summary = menu.price_summary
        self.assertIn('20,00', summary)
        self.assertIn('GBP', summary)
        self.assertIn('25,00', summary)  # coste en euros
        self.assertNotIn('Venta', summary)  # ticket 30/11 (tarde): la venta ya sale en su propio campo
        self.assertNotIn('31,25', summary)
        self.assertIn('€', summary)

    def test_foreign_menu_not_converted_says_so(self):
        with patch('odoo.addons.restagrup_restaurants.models.restaurant_menu.RestaurantMenu._restagrup_auto_convert'):  # sin conversión automática: el menú queda sin cambio
            summary = self._menu(self.londres, 20.0).price_summary
        self.assertIn('GBP', summary)
        self.assertIn('sin convertir', summary)

    def test_euro_menu_summary_has_no_conversion_part(self):
        summary = self._menu(self.madrid, 20.0).price_summary
        self.assertIn('20,00', summary)
        self.assertNotIn('GBP', summary)
        self.assertNotIn('sin convertir', summary)
        self.assertNotIn('Venta', summary)
        self.assertNotIn('24,00', summary)

    def test_summary_is_not_stored_and_follows_the_price(self):
        menu = self._menu(self.madrid, 20.0)
        menu.cost_price = 30.0
        self.assertIn('30,00', menu.price_summary)

    def test_cost_label_has_local_currency_symbol(self):
        """Ticket 30/11 (tarde, punto 5): «20,00 £» y no «20,00» a secas (la libra puede estar archivada)."""
        self.assertEqual(self._menu(self.londres, 20.0).cost_price_label, '20,00 £')
        self.assertEqual(self._menu(self.madrid, 20.0).cost_price_label, '20,00 €')

    def test_preview_form_uses_cost_label(self):
        arch = self.Menu.get_view(self.env.ref('restagrup_restaurants.view_restaurant_menu_preview_form').id)['arch']
        self.assertIn('cost_price_label', arch)

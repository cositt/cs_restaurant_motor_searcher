# -*- coding: utf-8 -*-
"""Reunión 01/12 (caso Galata): al poner la moneda local a la ficha el menú seguía en euros hasta pulsar «Convertir a
euros». Ahora la conversión es automática (cambio del BCE) y el precio sale en las dos monedas."""
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

FETCH = 'odoo.addons.restagrup_restaurants.models.exchange.RestagrupExchange._fetch_rates'


@tagged('post_install', '-at_install')
class TestAutoFx(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.exchange = cls.env['restagrup.exchange']
        cls.try_currency = cls.exchange.currency_by_code('TRY')
        cls.env['res.currency.rate'].sudo().search([('currency_id', '=', cls.try_currency.id)]).unlink()

    def _rate(self, value=50.0, currency=None):
        currency = currency or self.try_currency
        self.env['res.currency.rate'].sudo().create({
            'currency_id': currency.id, 'company_id': self.env.company.id,
            'name': fields.Date.context_today(self.env['res.partner']), 'rate': value})

    def _restaurant(self, code='TRY'):
        return self.env['res.partner'].create({
            'name': 'Rest Cambio', 'is_restaurant': True, 'restaurant_currency_code': code})

    def _menu(self, partner, price=500.0):
        return self.env['restagrup.restaurant.menu'].create({
            'name': 'Menú cambio', 'partner_id': partner.id, 'cost_price': price})

    def test_menu_in_foreign_currency_is_converted_with_the_stored_rate(self):
        self._rate(50.0)
        menu = self._menu(self._restaurant())
        self.assertAlmostEqual(menu.exchange_rate, 0.02)
        self.assertEqual(menu.rate_date, fields.Date.context_today(menu))
        self.assertEqual(menu.cost_price_eur, 10.0)

    def test_without_a_stored_rate_it_asks_the_ecb(self):
        with patch(FETCH, return_value={'TRY': 40.0}) as fetch:
            menu = self._menu(self._restaurant(), 400.0)
        fetch.assert_called()
        self.assertEqual(menu.cost_price_eur, 10.0)

    def test_if_the_ecb_is_down_the_menu_is_still_saved(self):
        with patch(FETCH, side_effect=UserError('BCE caído')):
            menu = self._menu(self._restaurant())
        self.assertTrue(menu)
        self.assertFalse(menu.exchange_rate)

    def test_euro_menus_are_untouched(self):
        with patch(FETCH) as fetch:
            menu = self._menu(self._restaurant('EUR'), 25.0)
        fetch.assert_not_called()
        self.assertEqual(menu.cost_price_eur, 25.0)

    def test_changing_the_restaurant_currency_converts_its_menus(self):
        self._rate(50.0)
        partner = self._restaurant('EUR')
        menu = self._menu(partner, 500.0)
        self.assertEqual(menu.cost_price_eur, 500.0)
        partner.restaurant_currency_code = 'TRY'
        self.assertEqual(menu.currency_id, self.try_currency)
        self.assertEqual(menu.cost_price_eur, 10.0)

    def test_changing_to_another_currency_drops_the_stale_rate(self):
        self._rate(50.0)
        gbp = self.exchange.currency_by_code('GBP')
        self.env['res.currency.rate'].sudo().search([('currency_id', '=', gbp.id)]).unlink()
        self._rate(0.8, gbp)
        partner = self._restaurant('TRY')
        menu = self._menu(partner, 500.0)
        self.assertEqual(menu.cost_price_eur, 10.0)
        partner.restaurant_currency_code = 'GBP'
        self.assertAlmostEqual(menu.cost_price_eur, 625.0)  # 500 £ a 1,25 € por libra

    def test_manual_price_in_euros_becomes_local_price_for_a_foreign_restaurant(self):
        self._rate(50.0)
        partner = self._restaurant()
        lead = self.env['crm.lead'].create({'name': 'Grupo FX'})
        search = self.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 5})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': search.id, 'source': 'partner', 'name': 'Rest Cambio', 'partner_id': partner.id,
            'quote_price_pp': 25.0})
        line.action_register_quote()
        self.assertEqual(line.menu_id.cost_price, 1250.0)  # 25 € = 1.250 liras
        self.assertEqual(line.menu_id.cost_price_eur, 25.0)

    def test_the_line_shows_both_currencies(self):
        self._rate(50.0)
        menu = self._menu(self._restaurant(), 500.0)
        lead = self.env['crm.lead'].create({'name': 'Grupo FX2'})
        search = self.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 5})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': search.id, 'source': 'partner', 'name': 'Rest Cambio', 'partner_id': menu.partner_id.id,
            'menu_id': menu.id})
        self.assertTrue(line.menu_is_foreign)
        self.assertIn('TRY', line.menu_price_local)
        self.assertIn('10,00 €', line.menu_price_local)

    def test_local_price_text_for_the_templates_uses_the_local_symbol(self):
        self._rate(50.0)
        partner = self._restaurant()
        text = partner.restagrup_local_price_text(10.0)
        self.assertEqual(text, '≈ 500,00 %s' % (self.try_currency.symbol or 'TRY'))
        self.assertNotIn('€', text)

    def test_local_price_text_is_empty_for_euro_restaurants_or_without_rate(self):
        self.assertEqual(self._restaurant('EUR').restagrup_local_price_text(10.0), '')
        self.assertEqual(self._restaurant().restagrup_local_price_text(10.0), '')  # sin cambio guardado

    def test_search_line_shows_both_currencies_in_every_price(self):
        self._rate(50.0)
        partner = self._restaurant()
        lead = self.env['crm.lead'].create({'name': 'Grupo'})
        search = self.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 10})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': search.id, 'source': 'google', 'name': 'Rest Cambio', 'partner_id': partner.id,
            'quote_price_pp': 10.0})
        self.assertIn('500,00', line.quote_price_local)
        self.assertIn('500,00', line._quote_price_text())
        self.assertTrue(line.client_price_local or not (line.quote_client_price_per_person or line.known_price_pp))

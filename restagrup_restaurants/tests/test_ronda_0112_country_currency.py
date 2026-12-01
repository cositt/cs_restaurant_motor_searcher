# -*- coding: utf-8 -*-
"""Reunión 01/12: al añadir un restaurante de Google de fuera de España (Galata, Estambul) la ficha se quedaba sin
país y con moneda EUR, así que sus menús no salían en liras. El país sale del final de la dirección de Google y la
moneda del país (si es de las que usa Restagrup)."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from .test_ronda_0112_google_website import REQUESTS_GET, _google


@tagged('post_install', '-at_install')
class TestCountryCurrency(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('restagrup.google_places_api_key', 'clave-de-prueba')
        lead = cls.env['crm.lead'].create({'name': 'Grupo Estambul'})
        cls.search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 10})
        cls.Partner = cls.env['res.partner']

    def _add(self, address, place_id):
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Restaurante %s' % place_id,
            'google_place_id': place_id, 'address': address})
        with patch(REQUESTS_GET, new=_google()):
            line.action_add_as_partner()
        return line.partner_id

    def test_country_is_read_from_the_end_of_the_address(self):
        for address, code in (
                ('Kemankeş Cd. 1, 34425 Beyoğlu/İstanbul, Türkiye', 'TR'),
                ('Kemankeş Cd. 1, Beyoğlu, Turkey', 'TR'),
                ('10 Downing St, London SW1A 2AA, United Kingdom', 'GB'),
                ('Calle Mayor 1, 28013 Madrid, España', 'ES'),
                ('Rue de Rivoli 5, 75001 Paris, France', 'FR')):
            country = self.Partner._restagrup_country_from_address(address)
            self.assertEqual(country.code, code, address)

    def test_no_country_when_the_address_does_not_end_with_one(self):
        self.assertFalse(self.Partner._restagrup_country_from_address('Kemankeş Cd. 1, Beyoğlu'))
        self.assertFalse(self.Partner._restagrup_country_from_address(False))

    def test_google_restaurant_in_istanbul_gets_country_and_lira(self):
        partner = self._add('Kemankeş Cd. 1, 34425 Beyoğlu/İstanbul, Türkiye', 'ist-1')
        self.assertEqual(partner.country_id.code, 'TR')
        self.assertEqual(partner.restaurant_currency_code, 'TRY')

    def test_spanish_google_restaurant_keeps_euro(self):
        partner = self._add('Calle Mayor 1, 28013 Madrid, España', 'mad-1')
        self.assertEqual(partner.country_id.code, 'ES')
        self.assertEqual(partner.restaurant_currency_code, 'EUR')

    def test_country_without_one_of_our_currencies_stays_euro(self):
        partner = self._add('Main St 1, Tokyo, Japan', 'tok-1')
        self.assertEqual(partner.country_id.code, 'JP')
        self.assertEqual(partner.restaurant_currency_code, 'EUR')

    def test_existing_record_without_country_gets_it_but_never_overwritten(self):
        bare = self.Partner.create({'name': 'Sin país', 'is_restaurant': True, 'restaurant_google_place_id': 'ex-1'})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Sin país', 'google_place_id': 'ex-1',
            'address': 'Kemankeş Cd. 1, Beyoğlu, Türkiye'})
        with patch(REQUESTS_GET, new=_google()):
            line.action_add_as_partner()
        self.assertEqual(bare.country_id.code, 'TR')
        self.assertEqual(bare.restaurant_currency_code, 'TRY')
        spain = self.Partner.create({
            'name': 'Con país', 'is_restaurant': True, 'restaurant_google_place_id': 'ex-2',
            'country_id': self.env.ref('base.es').id})
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Con país', 'google_place_id': 'ex-2',
            'address': 'Kemankeş Cd. 1, Beyoğlu, Türkiye'})
        with patch(REQUESTS_GET, new=_google()):
            line.action_add_as_partner()
        self.assertEqual(spain.country_id.code, 'ES')
        self.assertEqual(spain.restaurant_currency_code, 'EUR')

    def test_the_currency_follows_the_country(self):
        partner = self.Partner.create({
            'name': 'Nuevo', 'is_restaurant': True, 'country_id': self.env.ref('base.tr').id})
        self.assertEqual(partner.restaurant_currency_code, 'TRY')
        partner.country_id = self.env.ref('base.es')
        self.assertEqual(partner.restaurant_currency_code, 'EUR')

    def test_without_country_the_currency_is_kept(self):
        partner = self.Partner.create({'name': 'Galata', 'is_restaurant': True, 'restaurant_currency_code': 'TRY'})
        self.assertEqual(partner.restaurant_currency_code, 'TRY')
        partner.country_id = False
        self.assertEqual(partner.restaurant_currency_code, 'TRY')

    def test_the_currency_can_still_be_corrected_by_hand(self):
        partner = self.Partner.create({
            'name': 'Manual', 'is_restaurant': True, 'country_id': self.env.ref('base.es').id})
        partner.restaurant_currency_code = 'GBP'
        self.assertEqual(partner.restaurant_currency_code, 'GBP')

    def test_changing_the_country_recalculates_the_menus(self):
        partner = self.Partner.create({
            'name': 'Con menú', 'is_restaurant': True, 'country_id': self.env.ref('base.es').id})
        menu = self.env['restagrup.restaurant.menu'].create({'name': 'Menú', 'partner_id': partner.id, 'cost_price': 100})
        self.assertEqual(menu.currency_id.name, 'EUR')
        with patch('odoo.addons.restagrup_restaurants.models.restaurant_menu.RestaurantMenu._restagrup_auto_convert'):
            partner.country_id = self.env.ref('base.tr')
        self.assertEqual(partner.restaurant_currency_code, 'TRY')
        self.assertEqual(menu.currency_id.name, 'TRY')
        self.assertFalse(menu.exchange_rate)

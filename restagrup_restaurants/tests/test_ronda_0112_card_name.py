# -*- coding: utf-8 -*-
"""Ronda de ajustes 01/12: el nombre de una tarjeta de restaurante lleva a su ficha. Si el resultado viene de Google y aún
no está en Odoo, antes de crear la ficha se pide confirmación (crearla pide el teléfono a Google, que es de pago)."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

PHONE = 'odoo.addons.restagrup_restaurants.models.restaurant_search.RestaurantSearchLine._fetch_google_phone'


@tagged('post_install', '-at_install')
class TestCardNameOpensRecord(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        lead = cls.env['crm.lead'].create({'name': 'Grupo Jerez'})
        cls.search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Jerez', 'min_capacity': 10})
        cls.Line = cls.env['restagrup.restaurant.search.line']

    def _google_line(self, place_id='place-1', name='La Tranca'):
        return self.Line.create({
            'search_id': self.search.id, 'source': 'google', 'name': name, 'google_place_id': place_id,
            'address': 'Calle Larga 1, 11403 Jerez de la Frontera, España'})

    def test_card_with_record_opens_it_directly(self):
        partner = self.env['res.partner'].create({'name': 'Casa Lola', 'is_restaurant': True})
        line = self.Line.create({'search_id': self.search.id, 'source': 'partner', 'name': 'Casa Lola',
                                 'partner_id': partner.id})
        action = line.action_open_restaurant()
        self.assertEqual((action['res_model'], action['res_id']), ('res.partner', partner.id))

    def test_google_card_asks_before_creating_anything(self):
        line = self._google_line()
        before = self.env['res.partner'].search_count([('is_restaurant', '=', True)])
        action = line.action_open_restaurant()
        self.assertEqual(action['res_model'], 'restagrup.add.partner.confirm')
        self.assertEqual(action['target'], 'new')
        self.assertFalse(line.partner_id)
        self.assertEqual(self.env['res.partner'].search_count([('is_restaurant', '=', True)]), before)
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertIn('La Tranca', wizard.message)

    def test_confirming_creates_the_record_and_opens_it(self):
        line = self._google_line()
        wizard = self.env['restagrup.add.partner.confirm'].create({'line_id': line.id})
        with patch(PHONE):
            action = wizard.action_confirm()
        self.assertTrue(line.partner_id)
        self.assertTrue(line.partner_id.is_restaurant)
        self.assertEqual((action['res_model'], action['res_id']), ('res.partner', line.partner_id.id))

    def test_confirming_links_the_existing_record_instead_of_duplicating(self):
        existing = self.env['res.partner'].create({
            'name': 'La Tranca', 'is_restaurant': True, 'restaurant_google_place_id': 'place-dup'})
        line = self._google_line(place_id='place-dup')
        wizard = self.env['restagrup.add.partner.confirm'].create({'line_id': line.id})
        with patch(PHONE):
            action = wizard.action_confirm()
        self.assertEqual(line.partner_id, existing)
        self.assertEqual(action['res_id'], existing.id)
        self.assertEqual(self.env['res.partner'].search_count([('restaurant_google_place_id', '=', 'place-dup')]), 1)

    def test_card_name_is_always_a_link(self):
        arch = self.env['restagrup.restaurant.search'].get_view(view_type='form')['arch']
        self.assertIn('name="action_open_restaurant"', arch)
        self.assertNotIn('t-if="record.partner_id.raw_value" name="action_open_restaurant"', arch)
        form = self.env['restagrup.add.partner.confirm'].get_view(view_type='form')['arch']
        self.assertIn('name="action_confirm"', form)

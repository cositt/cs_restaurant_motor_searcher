# -*- coding: utf-8 -*-
"""Ticket de Conchita 30/11 (tarde, punto 4): completar las fichas por las vías gratuitas.

- Horario de apertura: campo de la ficha, se pide en la campaña de datos y la IA lo lee en la respuesta.
- Zona: se rellena sola desde OpenStreetMap (gratis) a partir de la dirección, sin pisar lo escrito a mano.
"""
import json
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase, tagged

REQUESTS_GET = 'odoo.addons.restagrup_restaurants.models.partner_zone_osm.requests.get'
SLEEP = 'odoo.addons.restagrup_restaurants.models.partner_zone_osm.time.sleep'


def _osm(*results):
    response = MagicMock()
    response.json.return_value = list(results)
    response.raise_for_status.return_value = None
    return response


@tagged('post_install', '-at_install')
class TestHoursField(TransactionCase):

    def test_hours_are_required_and_requested(self):
        partner = self.env['res.partner'].create({'name': 'Casa Horario', 'is_restaurant': True})
        self.assertIn('Horario', partner.restaurant_missing_fields)
        self.assertTrue(any('orario' in label for label in partner._restaurant_request_labels()))
        partner.restaurant_opening_hours = 'L-S 13:00-16:00 y 20:00-23:30'
        self.assertNotIn('Horario', partner.restaurant_missing_fields)

    def test_ai_reply_proposes_the_hours(self):
        from odoo.addons.restagrup_restaurants.models.restaurant_search_line_data import RestaurantSearchLineData
        proposal = RestaurantSearchLineData._clean_data_proposal({'horario': 'Todos los días 13-16 y 20-23'})
        self.assertEqual(proposal, {'restaurant_opening_hours': 'Todos los días 13-16 y 20-23'})
        self.assertEqual(RestaurantSearchLineData._clean_data_proposal({'horario': None}), {})

    def test_ai_prompt_asks_for_the_hours(self):
        from odoo.addons.restagrup_restaurants.models.restaurant_search_line_data import EXTRACT_DATA_SYSTEM_PROMPT
        self.assertIn('"horario"', EXTRACT_DATA_SYSTEM_PROMPT)


@tagged('post_install', '-at_install')
class TestZoneFromOsm(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.spain = cls.env.ref('base.es')
        cls.Partner = cls.env['res.partner']

    def _restaurant(self, name='Casa Zona', **extra):
        vals = {'name': name, 'is_restaurant': True, 'street': 'Calle Mayor 1', 'city': 'Madrid',
                'zip': '28013', 'country_id': self.spain.id}
        vals.update(extra)
        return self.Partner.create(vals)

    def test_zone_is_filled_from_the_address(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_osm({'address': {'suburb': 'Chamberí', 'city': 'Madrid'}})), \
                patch(SLEEP):
            partner._restagrup_complete_zone_osm()
        self.assertEqual(partner.restaurant_zone, 'Chamberí')
        self.assertTrue(partner.restaurant_zone_lookup_date)

    def test_hand_written_zone_is_never_overwritten(self):
        partner = self._restaurant(restaurant_zone='Mi barrio')
        with patch(REQUESTS_GET, return_value=_osm({'address': {'suburb': 'Retiro'}})) as get, patch(SLEEP):
            partner._restagrup_complete_zone_osm()
        self.assertEqual(partner.restaurant_zone, 'Mi barrio')
        get.assert_not_called()

    def test_no_result_leaves_zone_empty_but_is_not_retried(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_osm()), patch(SLEEP):
            partner._restagrup_complete_zone_osm()
        self.assertFalse(partner.restaurant_zone)
        self.assertTrue(partner.restaurant_zone_lookup_date)

    def test_zone_equal_to_the_city_is_discarded(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_osm({'address': {'suburb': 'Madrid'}})), patch(SLEEP):
            partner._restagrup_complete_zone_osm()
        self.assertFalse(partner.restaurant_zone)

    def test_network_error_does_not_break_nor_mark_as_looked_up(self):
        import requests
        partner = self._restaurant()
        with patch(REQUESTS_GET, side_effect=requests.ConnectionError('boom')), patch(SLEEP):
            partner._restagrup_complete_zone_osm()
        self.assertFalse(partner.restaurant_zone)
        self.assertFalse(partner.restaurant_zone_lookup_date, 'se reintenta otro día')

    def test_request_follows_the_osm_policy(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_osm()) as get, patch(SLEEP) as sleep:
            partner._restagrup_complete_zone_osm()
        kwargs = get.call_args.kwargs
        self.assertIn('nominatim.openstreetmap.org', get.call_args.args[0])
        self.assertTrue(kwargs['headers']['User-Agent'])
        self.assertNotIn('@', kwargs['headers']['User-Agent'], 'sin datos personales en la cabecera')
        self.assertEqual(kwargs['params']['countrycodes'], 'es')
        sleep.assert_called()  # máximo una consulta por segundo

    def _isolate_batch(self):
        """Que los restaurantes que ya hubiera en la base no cuenten en la tanda."""
        self.Partner.search([('is_restaurant', '=', True)]).write({'restaurant_zone_lookup_date': '2026-01-01 00:00:00'})

    def test_batch_takes_only_pending_restaurants_up_to_the_limit(self):
        self._isolate_batch()
        done = self._restaurant('Ya mirada')
        done.restaurant_zone_lookup_date = '2026-11-01 10:00:00'
        pending = [self._restaurant('Pendiente %s' % i) for i in range(3)]
        with patch(REQUESTS_GET, return_value=_osm({'address': {'suburb': 'Centro'}})), patch(SLEEP):
            count = self.Partner._restagrup_zone_batch(limit=2)
        self.assertEqual(count, 2)
        self.assertEqual(len([p for p in pending if p.restaurant_zone_lookup_date]), 2)

    def test_batch_skips_restaurants_without_address(self):
        self._isolate_batch()
        self._restaurant('Sin calle', street=False)
        with patch(REQUESTS_GET) as get, patch(SLEEP):
            self.Partner._restagrup_zone_batch(limit=5)
        for call in get.call_args_list:
            self.assertNotIn('Sin calle', str(call))

    def test_list_action_is_capped(self):
        partners = self.Partner
        for i in range(3):
            partners |= self._restaurant('Lista %s' % i)
        with patch(REQUESTS_GET, return_value=_osm({'address': {'suburb': 'Centro'}})), patch(SLEEP):
            action = partners.action_complete_zone_osm()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertTrue(all(p.restaurant_zone == 'Centro' for p in partners))

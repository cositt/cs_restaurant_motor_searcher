# -*- coding: utf-8 -*-
"""Reunión 01/12: la zona que escribe Conchita («a la salida del Rey León») no se toca, y aparte, como sugerencia,
«Zonas cercanas»: el barrio y los sitios turísticos a menos de 600 m, de OpenStreetMap (gratis)."""
from unittest.mock import MagicMock, patch

import requests

from odoo.tests.common import TransactionCase, tagged

GET = 'odoo.addons.restagrup_restaurants.models.partner_nearby_osm.requests.get'
SLEEP = 'odoo.addons.restagrup_restaurants.models.partner_nearby_osm.time.sleep'


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _osm(barrio='Malasaña', places=(), located=True):
    """Nominatim simulado: la búsqueda por dirección y la de sitios turísticos (con caja)."""
    def fake(url, **kwargs):
        params = kwargs.get('params') or {}
        if 'viewbox' in params:
            return _response([
                {'name': name, 'category': 'tourism', 'type': params['q'], 'lat': str(lat), 'lon': str(lon)}
                for name, lat, lon in places if params['q'] == 'attraction'])
        results = [{'lat': '40.4200', 'lon': '-3.7000', 'address': {'suburb': barrio, 'city': 'Madrid'}}] if located else []
        return _response(results)
    return fake


@tagged('post_install', '-at_install')
class TestNearbyZones(TransactionCase):

    def _restaurant(self, **vals):
        values = {'name': 'Rest Zona', 'is_restaurant': True, 'street': 'Calle Mayor 1', 'city': 'Madrid'}
        values.update(vals)
        return self.env['res.partner'].create(values)

    def test_fills_neighbourhood_and_nearest_landmarks_without_touching_the_zone(self):
        partner = self._restaurant(restaurant_zone='a la salida del Rey León')
        places = [('Plaza lejana', 40.4300, -3.7000), ('Teatro Cercano', 40.4202, -3.7001),
                  ('Museo Medio', 40.4210, -3.7000), ('Mirador', 40.4215, -3.7000), ('Otro', 40.4230, -3.7000)]
        with patch(GET, new=_osm(places=places)), patch(SLEEP):
            self.assertTrue(partner._restagrup_complete_nearby_osm())
        self.assertEqual(partner.restaurant_zone, 'a la salida del Rey León')
        self.assertTrue(partner.restaurant_nearby_zones.startswith('Malasaña'))
        self.assertIn('Teatro Cercano, Museo Medio, Mirador', partner.restaurant_nearby_zones)
        self.assertNotIn('Plaza lejana', partner.restaurant_nearby_zones)
        self.assertTrue(partner.restaurant_nearby_lookup_date)

    def test_existing_suggestions_are_never_overwritten(self):
        partner = self._restaurant(restaurant_nearby_zones='Cerca del Bernabéu')
        with patch(GET, new=_osm()) as mocked, patch(SLEEP):
            self.assertFalse(partner._restagrup_complete_nearby_osm())
        self.assertEqual(partner.restaurant_nearby_zones, 'Cerca del Bernabéu')

    def test_nothing_found_is_marked_so_it_is_not_asked_again(self):
        partner = self._restaurant()
        with patch(GET, new=_osm(located=False)), patch(SLEEP):
            self.assertFalse(partner._restagrup_complete_nearby_osm())
        self.assertFalse(partner.restaurant_nearby_zones)
        self.assertTrue(partner.restaurant_nearby_lookup_date)

    def test_openstreetmap_down_does_not_mark_it(self):
        partner = self._restaurant()
        with patch(GET, side_effect=requests.ConnectionError()), patch(SLEEP):
            self.assertFalse(partner._restagrup_complete_nearby_osm())
        self.assertFalse(partner.restaurant_nearby_lookup_date)

    def test_batch_only_takes_restaurants_not_yet_looked_up(self):
        done = self._restaurant(name='Ya mirado')
        done.restaurant_nearby_lookup_date = '2026-12-01 10:00:00'
        new = self._restaurant(name='Nuevo')
        with patch(GET, new=_osm(places=[('Teatro', 40.4201, -3.7)])), patch(SLEEP):
            self.env['res.partner']._restagrup_nearby_batch(limit=500)
        self.assertTrue(new.restaurant_nearby_zones)
        self.assertFalse(done.restaurant_nearby_zones)

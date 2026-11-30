# -*- coding: utf-8 -*-
"""Zona del restaurante gratis, desde OpenStreetMap (ticket de Conchita 30/11, punto 4).

Con la dirección de la ficha se pregunta a Nominatim (el buscador de OpenStreetMap) por el barrio o distrito y se
guarda en «Zona» solo si estaba vacía: lo escrito a mano no se toca. Es una vía gratuita con una condición de uso:
como mucho una consulta por segundo y sin datos personales en la cabecera. Una prueba con 49 restaurantes dio zona en
el 35 %; el resto queda vacío y se completa a mano o con la campaña de datos.
"""
import logging
import time

import requests

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

NOMINATIM_URL = 'https://nominatim.openstreetmap.org/search'
USER_AGENT = 'RestagrupCRM/1.0 (completar zona de fichas)'
SECONDS_BETWEEN_REQUESTS = 1.1
TIMEOUT = 15
ZONE_KEYS = ('suburb', 'neighbourhood', 'city_district', 'quarter')
CITY_KEYS = ('city', 'town', 'village', 'municipality')
MANUAL_BATCH_LIMIT = 100
CRON_BATCH_LIMIT = 40


class ResPartnerZoneOsm(models.Model):
    _inherit = 'res.partner'

    def _restagrup_osm_zone_from(self, address):
        """El barrio de la respuesta de OpenStreetMap, o '' si no hay o es el nombre de la propia ciudad."""
        zone = next((address.get(key) for key in ZONE_KEYS if address.get(key)), '')
        cities = {str(address.get(key)).lower() for key in CITY_KEYS if address.get(key)}
        cities.add((self.city or '').lower())
        return '' if zone.lower() in cities else zone

    def _restagrup_complete_zone_osm(self):
        """Rellena la zona vacía desde OpenStreetMap. Devuelve True si se rellenó."""
        self.ensure_one()
        if self.restaurant_zone or not (self.street and self.city):
            return False
        params = {'street': self.street, 'city': self.city, 'format': 'jsonv2', 'addressdetails': 1, 'limit': 1}
        if self.zip:
            params['postalcode'] = self.zip
        if self.country_id.code:
            params['countrycodes'] = self.country_id.code.lower()
        time.sleep(SECONDS_BETWEEN_REQUESTS)
        try:
            response = requests.get(NOMINATIM_URL, params=params, headers={'User-Agent': USER_AGENT}, timeout=TIMEOUT)
            response.raise_for_status()
            results = response.json()
        except (requests.RequestException, ValueError):
            _logger.warning('OpenStreetMap no ha respondido para el restaurante %s', self.id)
            return False  # sin marcar: se reintenta otro día
        zone = self._restagrup_osm_zone_from((results[0].get('address') or {}) if results else {})
        vals = {'restaurant_zone_lookup_date': fields.Datetime.now()}
        if zone:
            vals['restaurant_zone'] = zone
        self.write(vals)
        return bool(zone)

    @api.model
    def _restagrup_zone_batch(self, limit=CRON_BATCH_LIMIT):
        """Busca la zona de los restaurantes con dirección y sin zona que aún no se han mirado."""
        pending = self.search([
            ('is_restaurant', '=', True), ('restaurant_zone', 'in', (False, '')),
            ('restaurant_zone_lookup_date', '=', False), ('street', '!=', False), ('city', '!=', False),
        ], limit=limit, order='id')
        for partner in pending:
            partner._restagrup_complete_zone_osm()
        return len(pending)

    @api.model
    def _cron_complete_zone_osm(self):
        self._restagrup_zone_batch(CRON_BATCH_LIMIT)

    def action_complete_zone_osm(self):
        """Acción de la lista de contactos: completa la zona gratis de los restaurantes marcados (hasta 100)."""
        restaurants = self.filtered('is_restaurant')[:MANUAL_BATCH_LIMIT]
        found = sum(1 for partner in restaurants if partner._restagrup_complete_zone_osm())
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'success' if found else 'info', 'title': _('Zona desde OpenStreetMap'),
                'message': _('%(found)s zonas rellenadas de %(total)s restaurantes. Son automáticas: revísalas si '
                             'hace falta.', found=found, total=len(restaurants)),
            },
        }

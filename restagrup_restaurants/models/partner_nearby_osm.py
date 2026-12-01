# -*- coding: utf-8 -*-
"""Zonas cercanas del restaurante, gratis, desde OpenStreetMap (reunión 01/12 con Conchita).

Conchita escribe en «Zona» referencias propias («a la salida del Rey León») porque las agencias se lo piden así: eso no
se toca nunca. Aparte, como sugerencia, «Zonas cercanas»: el barrio y hasta tres sitios turísticos a menos de 600 m
(Nominatim, el buscador de OpenStreetMap, con una caja de 600 m alrededor). Solo rellena si está vacío. Condición de
uso gratuito: como mucho una consulta por segundo y sin datos personales en la cabecera. Se probó Overpass y el servidor
público se satura a diario; Nominatim, que ya usa la zona, responde siempre.
"""
import logging
import math
import time

import requests

from odoo import _, api, fields, models

from .partner_zone_osm import (CITY_KEYS, NOMINATIM_URL, TIMEOUT, USER_AGENT, ZONE_KEYS)

_logger = logging.getLogger(__name__)

SECONDS_BETWEEN_REQUESTS = 1.1
RADIUS_METERS = 600
MAX_LANDMARKS = 3
MANUAL_BATCH_LIMIT = 50
CRON_BATCH_LIMIT = 15
LANDMARK_KINDS = ('attraction', 'museum')  # una consulta por tipo


def _distance_meters(lat1, lon1, lat2, lon2):
    """Distancia aproximada entre dos puntos (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371000 * 2 * math.asin(math.sqrt(a))


class ResPartnerNearbyOsm(models.Model):
    _inherit = 'res.partner'

    restaurant_nearby_zones = fields.Char(
        string='Zonas cercanas', copy=False,
        help='Sugerencia automática (OpenStreetMap): el barrio y los sitios turísticos a menos de 600 m. Va aparte de '
             '«Zona», que es la referencia propia de Restagrup y no se toca.')
    restaurant_nearby_lookup_date = fields.Datetime(
        string='Zonas cercanas buscadas el', copy=False,
        help='Cuándo se buscaron las zonas cercanas en OpenStreetMap. Con fecha y sin zonas, no se encontró nada y no '
             'se vuelve a buscar.')

    def _restagrup_osm_locate(self):
        """(latitud, longitud, barrio) de la dirección de la ficha según Nominatim, o None si no hay respuesta."""
        params = {'street': self.street, 'city': self.city, 'format': 'jsonv2', 'addressdetails': 1, 'limit': 1}
        if self.zip:
            params['postalcode'] = self.zip
        if self.country_id.code:
            params['countrycodes'] = self.country_id.code.lower()
        response = requests.get(NOMINATIM_URL, params=params, headers={'User-Agent': USER_AGENT}, timeout=TIMEOUT)
        response.raise_for_status()
        results = response.json()
        if not results:
            return (None, None, '')
        address = results[0].get('address') or {}
        district = next((address.get(key) for key in ZONE_KEYS if address.get(key)), '')
        cities = {str(address.get(key)).lower() for key in CITY_KEYS if address.get(key)}
        cities.add((self.city or '').lower())
        if district.lower() in cities:
            district = ''
        return float(results[0]['lat']), float(results[0]['lon']), district

    def _restagrup_osm_landmarks(self, lat, lon):
        """Nombres de los sitios turísticos a menos de 600 m, del más cercano al más lejano."""
        delta_lat = RADIUS_METERS / 111000.0
        delta_lon = delta_lat / max(math.cos(math.radians(lat)), 0.1)
        viewbox = '%s,%s,%s,%s' % (lon - delta_lon, lat + delta_lat, lon + delta_lon, lat - delta_lat)
        found = []
        for kind in LANDMARK_KINDS:
            time.sleep(SECONDS_BETWEEN_REQUESTS)
            response = requests.get(
                NOMINATIM_URL, params={'q': kind, 'viewbox': viewbox, 'bounded': 1, 'format': 'jsonv2', 'limit': 8},
                headers={'User-Agent': USER_AGENT}, timeout=TIMEOUT)
            response.raise_for_status()
            for place in response.json():
                if place.get('name') and place.get('category') == 'tourism':
                    distance = _distance_meters(lat, lon, float(place['lat']), float(place['lon']))
                    if distance <= RADIUS_METERS:
                        found.append((distance, place['name']))
        names = []
        for _distance, name in sorted(found):
            if name not in names:
                names.append(name)
        return names[:MAX_LANDMARKS]

    def _restagrup_complete_nearby_osm(self):
        """Rellena las zonas cercanas vacías desde OpenStreetMap. Devuelve True si se rellenaron."""
        self.ensure_one()
        if self.restaurant_nearby_zones or not (self.street and self.city):
            return False
        time.sleep(SECONDS_BETWEEN_REQUESTS)
        try:
            lat, lon, district = self._restagrup_osm_locate()
            landmarks = self._restagrup_osm_landmarks(lat, lon) if lat is not None else []
        except (requests.RequestException, ValueError, KeyError):
            _logger.warning('OpenStreetMap no ha respondido (zonas cercanas) para el restaurante %s', self.id)
            return False  # sin marcar: se reintenta otro día
        parts = [district] if district else []
        if landmarks:
            parts.append(_('cerca de %s') % ', '.join(landmarks))
        vals = {'restaurant_nearby_lookup_date': fields.Datetime.now()}
        if parts:
            vals['restaurant_nearby_zones'] = ' · '.join(parts)
        self.write(vals)
        return bool(parts)

    @api.model
    def _restagrup_nearby_batch(self, limit=CRON_BATCH_LIMIT):
        pending = self.search([
            ('is_restaurant', '=', True), ('restaurant_nearby_zones', 'in', (False, '')),
            ('restaurant_nearby_lookup_date', '=', False), ('street', '!=', False), ('city', '!=', False),
        ], limit=limit, order='id')
        for partner in pending:
            partner._restagrup_complete_nearby_osm()
        return len(pending)

    @api.model
    def _cron_complete_nearby_osm(self):
        self._restagrup_nearby_batch(CRON_BATCH_LIMIT)

    def action_complete_nearby_osm(self):
        """Acción de la lista de contactos: busca las zonas cercanas (gratis) de los restaurantes marcados (hasta 50)."""
        restaurants = self.filtered('is_restaurant')[:MANUAL_BATCH_LIMIT]
        found = sum(1 for partner in restaurants if partner._restagrup_complete_nearby_osm())
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'success' if found else 'info', 'title': _('Zonas cercanas desde OpenStreetMap'),
                'message': _('%(found)s restaurantes con zonas cercanas de %(total)s. Son sugerencias automáticas; '
                             'la zona de Restagrup no se toca.', found=found, total=len(restaurants)),
            },
        }

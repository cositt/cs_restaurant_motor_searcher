# -*- coding: utf-8 -*-
"""Reunión 01/12: al añadir un restaurante de Google la ficha recoge todo lo útil que da Google en la misma consulta
de contacto: horario (sin confirmar), enlace de Maps, zona (barrio), país y si está cerrado para siempre."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from .test_ronda_0112_google_website import REQUESTS_GET, _details_calls, _google

RESULT = {
    'formatted_phone_number': '+90 212 000 00 00',
    'website': 'https://galata.example',
    'opening_hours': {'weekday_text': [
        'lunes: 12:00–23:00', 'martes: 12:00–23:00', 'miércoles: 12:00–23:00', 'jueves: 12:00–23:00',
        'viernes: 12:00–00:00', 'sábado: 12:00–00:00', 'domingo: Cerrado']},
    'url': 'https://maps.google.com/?cid=123',
    'business_status': 'OPERATIONAL',
    'address_components': [
        {'long_name': 'Beyoğlu', 'short_name': 'Beyoğlu', 'types': ['sublocality_level_1', 'sublocality']},
        {'long_name': 'İstanbul', 'short_name': 'İstanbul', 'types': ['administrative_area_level_1']},
        {'long_name': 'Türkiye', 'short_name': 'TR', 'types': ['country', 'political']}],
}


@tagged('post_install', '-at_install')
class TestGoogleData(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('restagrup.google_places_api_key', 'clave-de-prueba')
        lead = cls.env['crm.lead'].create({'name': 'Grupo Datos Google'})
        cls.search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 10})

    def _add(self, place_id='dat-1', address='Kemankeş Cd. 1, Beyoğlu', **result):
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Galata Datos',
            'google_place_id': place_id, 'address': address})
        get = _google(**dict(RESULT, **result))
        with patch(REQUESTS_GET, new=get):
            line.action_add_as_partner()
        return line, get

    def test_one_call_asks_for_everything_useful_in_spanish(self):
        _line, get = self._add()
        calls = _details_calls(get)
        self.assertEqual(len(calls), 1)
        params = calls[0].kwargs['params']
        for field in ('opening_hours', 'url', 'business_status', 'address_component', 'website'):
            self.assertIn(field, params['fields'])
        self.assertEqual(params.get('language'), 'es')

    def test_opening_hours_go_to_the_file_flagged_as_unconfirmed(self):
        line, _get = self._add()
        partner = line.partner_id
        self.assertIn('lunes: 12:00–23:00', partner.restaurant_opening_hours)
        self.assertIn('domingo: Cerrado', partner.restaurant_opening_hours)
        self.assertTrue(partner.restaurant_hours_web_date)  # marca de «sin confirmar»: no se vuelve a buscar en su web
        self.assertTrue(any('Google' in (m.body or '') and 'sin confirmar' in (m.body or '')
                            for m in partner.message_ids))

    def test_maps_link_zone_and_country_are_saved(self):
        partner = self._add()[0].partner_id
        self.assertEqual(partner.restaurant_maps_url, 'https://maps.google.com/?cid=123')
        self.assertEqual(partner.restaurant_zone, 'Beyoğlu')
        self.assertEqual(partner.country_id.code, 'TR')
        self.assertEqual(partner.restaurant_currency_code, 'TRY')

    def test_country_code_from_google_wins_over_the_address_text(self):
        partner = self._add('dat-2', address='Kemankeş Cd. 1, Beyoğlu, Spain')[0].partner_id
        self.assertEqual(partner.country_id.code, 'TR')

    def test_permanently_closed_is_flagged_in_the_file(self):
        partner = self._add('dat-3', business_status='CLOSED_PERMANENTLY')[0].partner_id
        self.assertTrue(any('cerrado' in (m.body or '').lower() and 'Google' in (m.body or '')
                            for m in partner.message_ids))

    def test_operational_place_has_no_closed_warning(self):
        partner = self._add('dat-4')[0].partner_id
        self.assertFalse(any('cerrado permanentemente' in (m.body or '').lower() for m in partner.message_ids))

    def test_existing_data_is_never_overwritten(self):
        mine = self.env['res.partner'].create({
            'name': 'Galata mío', 'is_restaurant': True, 'restaurant_google_place_id': 'dat-5',
            'restaurant_opening_hours': 'L-D 13:00-16:00', 'restaurant_zone': 'Junto a la torre',
            'restaurant_maps_url': 'https://mi.mapa'})
        self._add('dat-5')
        self.assertEqual(mine.restaurant_opening_hours, 'L-D 13:00-16:00')
        self.assertEqual(mine.restaurant_zone, 'Junto a la torre')
        self.assertEqual(mine.restaurant_maps_url, 'https://mi.mapa')

    def test_result_without_extras_still_works(self):
        line = self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Sin extras', 'google_place_id': 'dat-6',
            'address': 'Calle Mayor 1, 28013 Madrid, España'})
        with patch(REQUESTS_GET, new=_google(website='https://x.example')):
            line.action_add_as_partner()
        self.assertFalse(line.partner_id.restaurant_opening_hours)
        self.assertEqual(line.partner_id.restaurant_maps_url, line.google_maps_url)  # el de la tarjeta, por place_id

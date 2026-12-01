# -*- coding: utf-8 -*-
"""Ronda de ajustes 01/12: al añadir como contacto un restaurante de Google (caso «Galata Sanat Restaurant») la ficha
se quedaba sin web: la consulta a Google solo pedía el teléfono. Ahora pide también la web en la misma llamada y la
guarda, sin pisar la que ya tuviera la ficha."""
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase, tagged

REQUESTS_GET = 'odoo.addons.restagrup_restaurants.models.restaurant_search.requests.get'


def _google(**result):
    """requests.get falso: las consultas a Places Details devuelven `result`; cualquier otra página sale vacía."""
    def fake(url, **kwargs):
        response = MagicMock()
        response.raise_for_status.return_value = None
        if 'place/details' in url:
            response.json.return_value = {'status': 'OK', 'result': result}
        else:
            response.text = '<html></html>'
        return response
    return MagicMock(side_effect=fake)


def _details_calls(get):
    return [call for call in get.call_args_list if 'place/details' in call.args[0]]


@tagged('post_install', '-at_install')
class TestGoogleWebsite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('restagrup.google_places_api_key', 'clave-de-prueba')
        lead = cls.env['crm.lead'].create({'name': 'Grupo Estambul'})
        cls.search = cls.env['restagrup.restaurant.search'].create({
            'lead_id': lead.id, 'city': 'Estambul', 'min_capacity': 10})

    def _line(self, place_id='gal-1'):
        return self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'google', 'name': 'Galata Sanat Restaurant',
            'google_place_id': place_id, 'address': 'Kemankeş Cd. 1, Beyoğlu, Estambul'})

    def test_website_and_phone_from_google_are_saved_in_the_new_record(self):
        line = self._line()
        with patch(REQUESTS_GET, new=_google(
                formatted_phone_number='+90 212 000 00 00', website='https://galata.example')):
            line.action_add_as_partner()
        self.assertEqual(line.partner_id.website, 'https://galata.example')
        self.assertEqual(line.partner_id.phone, '+90 212 000 00 00')

    def test_one_single_call_asks_for_phone_and_website(self):
        line = self._line()
        get = _google(website='https://galata.example')
        with patch(REQUESTS_GET, new=get):
            line.action_add_as_partner()
        calls = _details_calls(get)
        self.assertEqual(len(calls), 1)
        self.assertIn('website', calls[0].kwargs['params']['fields'])
        self.assertIn('formatted_phone_number', calls[0].kwargs['params']['fields'])

    def test_website_is_asked_even_when_the_result_already_had_a_phone(self):
        line = self._line()
        line.phone = '+90 212 111 11 11'
        with patch(REQUESTS_GET, new=_google(website='https://galata.example')):
            line.action_add_as_partner()
        self.assertEqual(line.partner_id.website, 'https://galata.example')
        self.assertEqual(line.partner_id.phone, '+90 212 111 11 11')

    def test_existing_record_gets_the_website_only_if_empty(self):
        empty = self.env['res.partner'].create({
            'name': 'Galata', 'is_restaurant': True, 'restaurant_google_place_id': 'gal-2'})
        with patch(REQUESTS_GET, new=_google(website='https://galata.example')):
            self._line('gal-2').action_add_as_partner()
        self.assertEqual(empty.website, 'https://galata.example')
        kept = self.env['res.partner'].create({
            'name': 'Otra', 'is_restaurant': True, 'restaurant_google_place_id': 'gal-3',
            'website': 'https://la-que-ya-tenia.example'})
        with patch(REQUESTS_GET, new=_google(website='https://galata.example')):
            self._line('gal-3').action_add_as_partner()
        self.assertEqual(kept.website, 'https://la-que-ya-tenia.example')

    def test_without_api_key_the_record_is_created_anyway(self):
        self.env['ir.config_parameter'].sudo().set_param('restagrup.google_places_api_key', '')
        line = self._line()
        with patch(REQUESTS_GET) as get:
            line.action_add_as_partner()
        get.assert_not_called()
        self.assertTrue(line.partner_id)
        self.assertFalse(line.partner_id.website)

    def test_google_without_website_leaves_it_empty(self):
        line = self._line()
        with patch(REQUESTS_GET, new=_google(formatted_phone_number='+90 1')):
            line.action_add_as_partner()
        self.assertFalse(line.partner_id.website)
        self.assertEqual(line.partner_id.phone, '+90 1')

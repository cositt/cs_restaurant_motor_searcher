# -*- coding: utf-8 -*-
"""Reunión 02/12: casi ningún restaurante tenía la web guardada (3 %), pero la mayoría tiene un correo con dominio
propio. Se deduce la web del correo (comprobando que responde) y el horario se lee, sin IA, de los datos
estructurados que muchas webs publican (schema.org); la IA queda para el resto."""
import json
from unittest.mock import MagicMock, patch

import requests

from odoo.tests.common import TransactionCase, tagged

REQUESTS_GET = 'odoo.addons.restagrup_restaurants.models.partner_web_hours.requests.get'
EXTRACT = 'odoo.addons.restagrup_core.models.llm_connector.RestagrupLlmConnector.extract_json'


def _page(html='<html><body>Restaurante</body></html>', status=200):
    response = MagicMock()
    response.text = html
    response.status_code = status
    response.raise_for_status.side_effect = None if status < 400 else requests.HTTPError('error')
    return response


def _jsonld(data):
    return '<html><head><script type="application/ld+json">%s</script></head><body>Casa</body></html>' % json.dumps(data)


@tagged('post_install', '-at_install')
class TestWebGuess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Partner = cls.env['res.partner']

    def _restaurant(self, email='reservas@elamigo.es', **extra):
        vals = {'name': 'El Amigo', 'is_restaurant': True, 'email': email}
        vals.update(extra)
        return self.Partner.create(vals)

    # --- deducir la web del correo ---

    def test_domain_candidates_skip_mail_providers_and_chains(self):
        guess = self.Partner._restagrup_website_candidates
        self.assertEqual(guess('reservas@elamigo.es'), ['https://elamigo.es', 'https://www.elamigo.es'])
        for email in ('a@gmail.com', 'a@hotmail.es', 'a@yahoo.it', 'a@orange.fr', 'a@icloud.com', 'a@aramark.es',
                      'a@hardrock.com', 'sin-arroba', '', False):
            self.assertEqual(guess(email), [], email)

    def test_website_is_guessed_when_the_domain_answers_and_noted_in_the_chatter(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page()):
            self.assertEqual(partner._restagrup_guess_website(), 'https://elamigo.es')
        self.assertEqual(partner.website, 'https://elamigo.es')
        self.assertIn('deducida del correo', ' '.join(partner.message_ids.mapped('body')).lower())

    def test_www_is_tried_when_the_bare_domain_fails(self):
        partner = self._restaurant()
        pages = {'https://elamigo.es': requests.ConnectionError('x'), 'https://www.elamigo.es': _page()}

        def fake(url, **kw):
            result = pages[url]
            if isinstance(result, Exception):
                raise result
            return result
        with patch(REQUESTS_GET, side_effect=fake):
            self.assertEqual(partner._restagrup_guess_website(), 'https://www.elamigo.es')

    def test_dead_domain_leaves_the_website_empty_and_is_not_retried(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, side_effect=requests.ConnectionError('x')):
            self.assertFalse(partner._restagrup_guess_website())
        self.assertFalse(partner.website)
        self.assertEqual(partner.restaurant_hours_web_attempts, -1)
        with patch(REQUESTS_GET, side_effect=requests.ConnectionError('x')) as get:
            self.Partner._restagrup_guess_websites_batch(1000)  # en dev hay más restaurantes con correo
        self.assertFalse([call for call in get.call_args_list if 'elamigo' in call.args[0]])

    def test_an_existing_website_is_never_replaced(self):
        partner = self._restaurant(website='https://propia.example')
        with patch(REQUESTS_GET) as get:
            self.assertFalse(partner._restagrup_guess_website())
        get.assert_not_called()
        self.assertEqual(partner.website, 'https://propia.example')

    def test_batch_guesses_only_restaurants_without_website_and_with_a_usable_domain(self):
        good = self._restaurant()
        free = self._restaurant(email='a@gmail.com')
        has_web = self._restaurant(email='b@otro.es', website='https://otro.es')
        with patch(REQUESTS_GET, return_value=_page()):
            self.Partner._restagrup_guess_websites_batch(50)
        self.assertEqual(good.website, 'https://elamigo.es')
        self.assertFalse(free.website)
        self.assertEqual(has_web.website, 'https://otro.es')

    # --- horario sin IA ---

    def test_hours_from_opening_hours_specification(self):
        html = _jsonld({'@type': 'Restaurant', 'openingHoursSpecification': [
            {'dayOfWeek': ['Monday', 'Tuesday', 'Wednesday'], 'opens': '13:00', 'closes': '16:00'},
            {'dayOfWeek': 'https://schema.org/Saturday', 'opens': '20:00', 'closes': '23:30'}]})
        self.assertEqual(self.Partner._restagrup_hours_from_jsonld(html), 'L-X 13:00-16:00; S 20:00-23:30')

    def test_closed_days_published_as_equal_opening_and_closing_time_are_skipped(self):
        html = _jsonld({'@type': 'Restaurant', 'openingHoursSpecification': [
            {'dayOfWeek': 'Sunday', 'opens': '00:00', 'closes': '00:00'},
            {'dayOfWeek': ['Monday', 'Tuesday'], 'opens': '13:00', 'closes': '16:00'}]})
        self.assertEqual(self.Partner._restagrup_hours_from_jsonld(html), 'L-M 13:00-16:00')

    def test_hours_from_opening_hours_text_inside_a_graph(self):
        html = _jsonld({'@graph': [{'@type': 'WebSite'}, {'@type': 'Restaurant', 'openingHours': ['Mo-Sa 13:00-16:00',
                                                                                                'Mo-Sa 20:00-23:30']}]})
        self.assertEqual(self.Partner._restagrup_hours_from_jsonld(html), 'Mo-Sa 13:00-16:00, Mo-Sa 20:00-23:30')

    def test_template_hours_published_by_web_plugins_are_discarded(self):
        """Prueba con 100 restaurantes de prod: «todos los días 09:00-17:00» y «hasta 23:59» son valores por defecto."""
        cases = (
            {'openingHours': ['Mo,Tu,We,Th,Fr,Sa,Su 09:00-17:00']},
            {'openingHours': 'Mo-Su 09:00-17:00'},
            {'openingHoursSpecification': [{'dayOfWeek': ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
                                                          'Saturday', 'Sunday'], 'opens': '09:00', 'closes': '17:00'}]},
            {'openingHoursSpecification': [
                {'dayOfWeek': ['Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'], 'opens': '00:00', 'closes': '01:00'},
                {'dayOfWeek': ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
                 'opens': '13:00', 'closes': '23:59'}]},
        )
        for case in cases:
            self.assertFalse(self.Partner._restagrup_hours_from_jsonld(_jsonld(dict(case, **{'@type': 'Restaurant'}))), case)

    def test_real_looking_hours_open_nine_to_five_on_weekdays_are_kept(self):
        html = _jsonld({'@type': 'Restaurant', 'openingHours': 'Mo-Fr 09:00-17:00'})
        self.assertEqual(self.Partner._restagrup_hours_from_jsonld(html), 'Mo-Fr 09:00-17:00')

    def test_no_structured_hours_or_broken_json_gives_nothing(self):
        broken = '<script type="application/ld+json">{no es json</script>'
        for html in ('<html></html>', broken, _jsonld({'@type': 'Restaurant', 'name': 'x'}), False):
            self.assertFalse(self.Partner._restagrup_hours_from_jsonld(html))

    def test_structured_hours_fill_the_field_without_calling_the_ai(self):
        partner = self._restaurant(website='https://casaweb.example')
        html = _jsonld({'@type': 'Restaurant', 'openingHours': 'Mo-Su 12:00-23:00'})
        with patch(REQUESTS_GET, return_value=_page(html)), patch(EXTRACT) as extract:
            self.assertTrue(partner._restagrup_complete_hours_from_web())
        extract.assert_not_called()
        self.assertEqual(partner.restaurant_opening_hours, 'Mo-Su 12:00-23:00')
        self.assertIn('sin confirmar', ' '.join(partner.message_ids.mapped('body')).lower())

    def test_manual_action_guesses_the_website_first(self):
        partner = self._restaurant()
        html = _jsonld({'@type': 'Restaurant', 'openingHours': 'Mo-Su 12:00-23:00'})
        with patch(REQUESTS_GET, return_value=_page(html)), patch(EXTRACT):
            partner.action_complete_hours_web()
        self.assertEqual(partner.website, 'https://elamigo.es')
        self.assertEqual(partner.restaurant_opening_hours, 'Mo-Su 12:00-23:00')

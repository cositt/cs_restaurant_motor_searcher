# -*- coding: utf-8 -*-
"""Ticket de Conchita 30/11 (tarde, punto 4): el horario también se lee, gratis, de la web del restaurante con la IA
que ya usamos. Solo rellena un horario vacío y deja constancia en la ficha de que no está confirmado."""
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase, tagged

REQUESTS_GET = 'odoo.addons.restagrup_restaurants.models.partner_web_hours.requests.get'
EXTRACT = 'odoo.addons.restagrup_core.models.llm_connector.RestagrupLlmConnector.extract_json'

HOME = '<html><head><style>.a{}</style></head><body><h1>Casa Web</h1><p>Horario: lunes a sábado de 13:00 a 16:00 ' \
       'y de 20:00 a 23:30. Domingo cerrado.</p><a href="/contacto">Contacto</a></body></html>'


def _page(html):
    response = MagicMock()
    response.text = html
    response.raise_for_status.return_value = None
    return response


@tagged('post_install', '-at_install')
class TestHoursFromWeb(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Partner = cls.env['res.partner']

    def _restaurant(self, name='Casa Web', **extra):
        vals = {'name': name, 'is_restaurant': True, 'website': 'https://casaweb.example'}
        vals.update(extra)
        return self.Partner.create(vals)

    def test_hours_are_read_from_the_web_and_flagged_as_unconfirmed(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(HOME)), \
                patch(EXTRACT, return_value=({'horario': 'L-S 13:00-16:00 y 20:00-23:30; domingo cerrado'}, 'groq')):
            self.assertTrue(partner._restagrup_complete_hours_from_web())
        self.assertEqual(partner.restaurant_opening_hours, 'L-S 13:00-16:00 y 20:00-23:30; domingo cerrado')
        self.assertTrue(partner.restaurant_hours_web_date)
        note = ' '.join(partner.message_ids.mapped('body'))
        self.assertIn('casaweb.example', note)
        self.assertIn('sin confirmar', note.lower())

    def test_hours_without_any_time_are_discarded(self):
        """Prod 02/12: la IA dejó «Tu, We, Th, Fr, Sa, Su -» (días sin horas) en una ficha."""
        for bad in ('Tu, We, Th, Fr, Sa, Su -', 'Lunes a domingo', 'cerrado por vacaciones', '-'):
            partner = self._restaurant(name='Casa %s' % bad[:4])
            with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=({'horario': bad}, 'groq')):
                self.assertFalse(partner._restagrup_complete_hours_from_web(), bad)
            self.assertFalse(partner.restaurant_opening_hours, bad)
            self.assertTrue(partner.restaurant_hours_web_date, bad)  # se mira una vez y no se repite

    def test_hours_with_a_time_or_open_all_day_are_kept(self):
        for good in ('L-D 10:00-00:00', 'Lunes a viernes 8.30-17.00', 'abierto 24h, todos los días', 'Abierto 24 horas'):
            partner = self._restaurant(name='Casa %s' % good[:6])
            with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=({'horario': good}, 'groq')):
                self.assertTrue(partner._restagrup_complete_hours_from_web(), good)
            self.assertEqual(partner.restaurant_opening_hours, good)

    def test_hand_written_hours_are_never_overwritten_and_nothing_is_fetched(self):
        partner = self._restaurant(restaurant_opening_hours='Mi horario')
        with patch(REQUESTS_GET) as get, patch(EXTRACT) as extract:
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        get.assert_not_called()
        extract.assert_not_called()
        self.assertEqual(partner.restaurant_opening_hours, 'Mi horario')

    def test_no_website_means_nothing_to_do(self):
        partner = self._restaurant(website=False)
        with patch(REQUESTS_GET) as get:
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        get.assert_not_called()

    def test_ai_without_hours_leaves_it_empty_but_not_retried(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=({'horario': None}, 'groq')):
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        self.assertFalse(partner.restaurant_opening_hours)
        self.assertTrue(partner.restaurant_hours_web_date)

    def test_ai_down_is_retried_later_and_counted(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=(None, None)):
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        self.assertFalse(partner.restaurant_hours_web_date)
        self.assertEqual(partner.restaurant_hours_web_attempts, 1)

    def test_ai_down_twice_is_discarded_not_retried_forever(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=(None, None)):
            partner._restagrup_complete_hours_from_web()
            partner._restagrup_complete_hours_from_web()
        self.assertTrue(partner.restaurant_hours_web_date)
        self.assertEqual(partner.restaurant_hours_web_attempts, 2)

    def test_retry_that_works_fills_the_hours(self):
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(HOME)):
            with patch(EXTRACT, return_value=(None, None)):
                partner._restagrup_complete_hours_from_web()
            with patch(EXTRACT, return_value=({'horario': 'L-D 13-16'}, 'g')):
                self.assertTrue(partner._restagrup_complete_hours_from_web())
        self.assertEqual(partner.restaurant_opening_hours, 'L-D 13-16')
        self.assertTrue(partner.restaurant_hours_web_date)

    def test_unreachable_web_is_retried_once_then_discarded(self):
        import requests
        partner = self._restaurant()
        with patch(REQUESTS_GET, side_effect=requests.ConnectionError('boom')):
            self.assertFalse(partner._restagrup_complete_hours_from_web())
            self.assertFalse(partner.restaurant_hours_web_date)
            self.assertEqual(partner.restaurant_hours_web_attempts, 1)
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        self.assertTrue(partner.restaurant_hours_web_date)

    def test_batch_puts_failed_ones_after_the_new_ones(self):
        self.Partner.search([('is_restaurant', '=', True)]).write({'restaurant_hours_web_date': '2026-01-01 00:00:00'})
        self._restaurant('Fallido', website='https://fallido.example', restaurant_hours_web_attempts=1)
        self._restaurant('Nuevo', website='https://nuevo.example')
        seen = []

        def fake_get(url, **kwargs):
            seen.append(url)
            return _page(HOME)

        with patch(REQUESTS_GET, side_effect=fake_get), patch(EXTRACT, return_value=({'horario': None}, 'g')):
            self.Partner._restagrup_hours_web_batch(limit=2)
        self.assertEqual(seen[0], 'https://nuevo.example')

    def test_page_text_reaches_the_ai_without_scripts_or_styles(self):
        partner = self._restaurant()
        html = HOME.replace('<style>.a{}</style>', '<style>.zzz{}</style><script>var secreto=1</script>')
        with patch(REQUESTS_GET, return_value=_page(html)), patch(EXTRACT, return_value=({'horario': None}, 'g')) as ai:
            partner._restagrup_complete_hours_from_web()
        sent = ai.call_args.args[1]
        self.assertIn('lunes a sábado', sent)
        self.assertNotIn('secreto', sent)
        self.assertNotIn('.zzz', sent)

    def test_only_http_links_are_followed(self):
        partner = self._restaurant(website='ftp://casaweb.example')
        with patch(REQUESTS_GET) as get:
            self.assertFalse(partner._restagrup_complete_hours_from_web())
        get.assert_not_called()

    def test_batch_and_list_action(self):
        self.Partner.search([('is_restaurant', '=', True)]).write({'restaurant_hours_web_date': '2026-01-01 00:00:00'})
        partners = self._restaurant('Uno') | self._restaurant('Dos') | self._restaurant('Tres')
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=({'horario': 'L-D 13-16'}, 'g')):
            self.assertEqual(self.Partner._restagrup_hours_web_batch(limit=2), 2)
            action = partners.action_complete_hours_web()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertTrue(all(p.restaurant_opening_hours == 'L-D 13-16' for p in partners))

    def test_page_with_xml_declaration_is_readable(self):
        """Prod 01/12: páginas XHTML con <?xml ... encoding?> hacían fallar al cron entero."""
        xhtml = '<?xml version="1.0" encoding="UTF-8"?>' + HOME
        partner = self._restaurant()
        with patch(REQUESTS_GET, return_value=_page(xhtml)), \
                patch(EXTRACT, return_value=({'horario': 'L-S 13:00-16:00'}, 'groq')):
            self.assertTrue(partner._restagrup_complete_hours_from_web())
        self.assertEqual(partner.restaurant_opening_hours, 'L-S 13:00-16:00')

    def test_one_unexpected_failure_does_not_stop_the_batch(self):
        broken = self._restaurant('Rota', website='https://rota.example')
        good = self._restaurant('Buena', website='https://buena.example')
        original = type(broken)._restagrup_complete_hours_from_web

        def flaky(record, stats=None):
            if record.id == broken.id:
                raise ValueError('boom')
            return original(record, stats)

        with patch.object(type(broken), '_restagrup_complete_hours_from_web', flaky), \
                patch(REQUESTS_GET, return_value=_page(HOME)), \
                patch(EXTRACT, return_value=({'horario': 'L-D 12:00-23:00'}, 'groq')):
            self.Partner._restagrup_hours_web_batch(limit=500)
        self.assertEqual(good.restaurant_opening_hours, 'L-D 12:00-23:00')
        self.assertTrue(broken.restaurant_hours_web_attempts >= 1)


    def _isolate(self, partners):
        """Solo estas fichas están pendientes: las demás de la base de pruebas se dan por miradas."""
        self.env.cr.execute(
            "UPDATE res_partner SET restaurant_hours_web_date = now() WHERE is_restaurant AND NOT (id = ANY(%s))",
            [partners.ids])
        self.env.invalidate_all()

    def test_round_stops_after_three_consecutive_failures(self):
        """Si la IA o las webs fallan 3 veces seguidas la ronda para (no se sigue golpeando ni se gastan intentos)."""
        partners = self.Partner.browse([self._restaurant('R%d' % i, website='https://r%d.example' % i).id for i in range(6)])
        self._isolate(partners)
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=(None, None)):
            self.Partner._restagrup_hours_web_batch(limit=500)
        tried = [p for p in partners if p.restaurant_hours_web_attempts > 0]
        self.assertEqual(len(tried), 3)

    def test_a_success_resets_the_failure_streak(self):
        partners = self.Partner.browse([self._restaurant('S%d' % i, website='https://s%d.example' % i).id for i in range(5)])
        self._isolate(partners)
        answers = [(None, None), (None, None), ({'horario': 'L-D 12:00-23:00'}, 'groq'),
                   (None, None), (None, None)]
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, side_effect=answers):
            self.Partner._restagrup_hours_web_batch(limit=500)
        self.assertEqual(len([p for p in partners if p.restaurant_hours_web_attempts > 0 or p.restaurant_opening_hours]), 5)

    def test_pause_between_restaurants(self):
        partners = self.Partner.browse([self._restaurant('P%d' % i, website='https://p%d.example' % i).id for i in range(3)])
        self._isolate(partners)
        with patch(REQUESTS_GET, return_value=_page(HOME)), patch(EXTRACT, return_value=({'horario': None}, 'groq')), \
                patch('odoo.addons.restagrup_restaurants.models.partner_web_hours.time.sleep') as sleep:
            self.Partner._restagrup_hours_web_batch(limit=500, pause=2)
        self.assertEqual(sleep.call_count, 2)

    def test_dead_websites_do_not_stop_the_round(self):
        """Webs muertas no cuentan para cortar la ronda: solo los fallos de la IA."""
        dead = self.Partner.browse([self._restaurant('D%d' % i, website='https://d%d.example' % i).id for i in range(5)])
        alive = self._restaurant('Viva', website='https://viva.example')
        self._isolate(dead | alive)
        import requests

        def get(url, **kw):
            if 'viva' in url:
                return _page(HOME)
            raise requests.RequestException('muerta')

        with patch(REQUESTS_GET, side_effect=get), patch(EXTRACT, return_value=({'horario': 'L-D 12:00-23:00'}, 'groq')):
            self.Partner._restagrup_hours_web_batch(limit=500)
        self.assertEqual(alive.restaurant_opening_hours, 'L-D 12:00-23:00')

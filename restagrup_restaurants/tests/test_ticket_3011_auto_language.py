# -*- coding: utf-8 -*-
"""Conchita 30/11 (8): idioma detectado por el país del restaurante o de la agencia. En «Revisar y enviar» se sugiere
traducir; en los correos automáticos (cola de aprobación) el texto ya llega traducido, con el original en español
guardado y a la vista; si el destinatario es de otro idioma nunca salen sin que una persona los apruebe."""
from unittest.mock import patch

from lxml import etree

from odoo.tests.common import TransactionCase, tagged

LLM_PATH = 'odoo.addons.restagrup_core.models.llm_connector.RestagrupLlmConnector.extract_json'
TRANSLATED = ({'asunto': 'Reminder', 'mensaje': 'Hello, any news?'}, 'groq')


@tagged('post_install', '-at_install')
class TestTicket3011AutoLanguage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Partner = cls.env['res.partner']
        cls.Language = cls.env['restagrup.mail.language']
        cls.queue = cls.env['restagrup.pending.mail']
        lead = cls.env['crm.lead'].create({'name': 'Grupo idioma'})
        cls.search = cls.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Lisboa', 'min_capacity': 10})

    def _country(self, code):
        return self.env['res.country'].search([('code', '=', code)], limit=1)

    def _partner(self, code=None, **vals):
        return self.Partner.create(dict({
            'name': 'Casa %s' % code, 'is_restaurant': True, 'email': 'casa@example.invalid',
            'country_id': self._country(code).id if code else False}, **vals))

    def _line(self, partner):
        return self.env['restagrup.restaurant.search.line'].create({
            'search_id': self.search.id, 'source': 'partner', 'name': partner.name, 'partner_id': partner.id,
            'etiqueta': 'solicitado'})

    def _mail(self, line, **vals):
        return self.queue.create(dict({
            'kind': 'quote_reminder', 'line_id': line.id, 'recipient_email': 'casa@example.invalid',
            'subject': 'Recordatorio', 'body': 'Hola, ¿alguna novedad?'}, **vals))

    # --- qué idioma toca ---

    def test_language_by_country(self):
        expected = {'PT': 'pt', 'FR': 'fr', 'IT': 'it', 'TR': 'tr', 'DE': 'en', 'DK': 'en', 'GB': 'en', 'US': 'en',
                    'ES': False, 'AD': False, 'MX': False, 'AR': False}
        for code, language in expected.items():
            self.assertEqual(self.Language.suggest(self._partner(code)), language, code)

    def test_no_country_means_no_suggestion(self):
        self.assertFalse(self.Language.suggest(self._partner()))

    def test_contact_inherits_the_country_of_its_company(self):
        company = self._partner('PT')
        contact = self.Partner.create({'name': 'Joao', 'parent_id': company.id, 'email': 'j@example.invalid'})
        self.assertEqual(self.Language.suggest(contact), 'pt')

    # --- correos automáticos (cola) ---

    def test_queued_mail_for_a_foreign_restaurant_arrives_translated_with_the_original(self):
        with patch(LLM_PATH, return_value=TRANSLATED):
            mail = self._mail(self._line(self._partner('GB')))
        self.assertEqual(mail.body, 'Hello, any news?')
        self.assertIn('Reminder', mail.subject)
        self.assertEqual(mail.translated_language, 'en')
        self.assertIn('Hola, ¿alguna novedad?', mail.original_body)

    def test_spanish_recipient_is_not_translated_and_the_ai_is_not_called(self):
        with patch(LLM_PATH, return_value=TRANSLATED) as mocked:
            mail = self._mail(self._line(self._partner('ES')))
        mocked.assert_not_called()
        self.assertFalse(mail.translated_language)
        self.assertEqual(mail.body[-len('Hola, ¿alguna novedad?'):], 'Hola, ¿alguna novedad?')

    def test_ai_failure_keeps_the_spanish_text_and_leaves_a_note(self):
        with patch(LLM_PATH, return_value=(None, None)):
            mail = self._mail(self._line(self._partner('FR')))
        self.assertFalse(mail.translated_language)
        self.assertIn('Hola, ¿alguna novedad?', mail.body)
        self.assertIn('No se pudo traducir', ' '.join(mail.message_ids.mapped('body')))

    def test_approving_keeps_the_original_in_the_chatter(self):
        line = self._line(self._partner('IT'))
        with patch(LLM_PATH, return_value=TRANSLATED):
            mail = self._mail(line)
        mail.action_approve()
        bodies = ' '.join(line.message_ids.mapped('body'))
        self.assertIn('Hello, any news?', bodies)
        self.assertIn('Versión original en español', bodies)
        self.assertIn('Hola, ¿alguna novedad?', bodies)

    # --- nunca sale solo si hay traducción ---

    def test_foreign_recipient_is_never_sent_automatically(self):
        self.env['restagrup.mail.template']._get('quote_reminder').sudo().write({'auto_send': True})
        self.assertTrue(self.queue._is_automatic('quote_reminder'))
        self.assertTrue(self.queue._is_automatic('quote_reminder', self._partner('ES')))
        self.assertFalse(self.queue._is_automatic('quote_reminder', self._partner('PT')))

    # --- ventana «Revisar y enviar» ---

    def _wizard(self, partner):
        line = self._line(partner)
        return self.env['restagrup.send.wizard'].browse(line.action_open_quote_request()['res_id'])

    def test_wizard_suggests_the_language_of_the_recipient(self):
        self.assertEqual(self._wizard(self._partner('PT')).suggested_language, 'pt')
        self.assertFalse(self._wizard(self._partner('ES')).suggested_language)

    def test_accepting_the_suggestion_translates(self):
        wizard = self._wizard(self._partner('DE'))
        with patch(LLM_PATH, return_value=({'asunto': 'Quote', 'mensaje': 'Hello'}, 'groq')):
            wizard.action_translate_suggested()
        self.assertEqual(wizard.language, 'en')
        self.assertEqual(wizard.body, 'Hello')

    def test_form_has_the_suggestion_notice(self):
        arch = self.env['restagrup.send.wizard'].get_view(view_type='form')['arch']
        root = etree.fromstring(arch.encode())
        notice = root.xpath('//div[@name="translate_suggestion"]')
        self.assertTrue(notice)
        self.assertIn('suggested_language', notice[0].get('invisible') or '')
        self.assertTrue(root.xpath('//button[@name="action_translate_suggested"]'))

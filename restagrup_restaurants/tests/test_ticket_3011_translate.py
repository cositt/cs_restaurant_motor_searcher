# -*- coding: utf-8 -*-
"""Conchita 30/11 (8): elegir el idioma en «Revisar y enviar» y traducir el correo con la IA que ya usamos (sin
servicios nuevos ni coste añadido). La traducción se revisa en la ventana antes de enviar; se puede volver al
original."""
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

WIZARD = 'restagrup.send.wizard'
LLM_PATH = 'odoo.addons.restagrup_core.models.llm_connector.RestagrupLlmConnector.extract_json'


@tagged('post_install', '-at_install')
class TestTicket3011Translate(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        lead = cls.env['crm.lead'].create({'name': 'Grupo traducción'})
        search = cls.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Madrid', 'min_capacity': 20})
        restaurant = cls.env['res.partner'].create({'name': 'Casa Test', 'is_restaurant': True, 'email': 'casa@example.com'})
        cls.line = cls.env['restagrup.restaurant.search.line'].create({
            'search_id': search.id, 'source': 'partner', 'name': 'Casa Test', 'partner_id': restaurant.id,
            'etiqueta': 'interesado'})
        action = cls.line.action_open_quote_request()
        cls.wizard = cls.env[WIZARD].browse(action['res_id'])
        cls.wizard.write({'subject': 'Presupuesto para grupos', 'body': 'Hola, queremos un menú para 40 personas.'})

    def _translate(self, language, result=('Group quote', 'Hello, we would like a menu for 40 people.')):
        self.wizard.language = language
        with patch(LLM_PATH, return_value=({'asunto': result[0], 'mensaje': result[1]}, 'groq')) as mocked:
            self.wizard.action_translate()
        return mocked

    def test_translate_replaces_subject_and_body(self):
        self._translate('en')
        self.assertEqual(self.wizard.subject, 'Group quote')
        self.assertEqual(self.wizard.body, 'Hello, we would like a menu for 40 people.')

    def test_prompt_names_the_language_and_protects_data(self):
        mocked = self._translate('de')
        system_prompt, user_content = mocked.call_args[0]
        self.assertIn('alemán', system_prompt.lower())
        self.assertIn('{', system_prompt, 'debe pedir que se respeten los marcadores entre llaves')
        self.assertIn('Presupuesto para grupos', user_content)
        self.assertIn('40 personas', user_content)

    def test_restore_original_text(self):
        self._translate('en')
        self.wizard.action_restore_original()
        self.assertEqual(self.wizard.subject, 'Presupuesto para grupos')
        self.assertEqual(self.wizard.body, 'Hola, queremos un menú para 40 personas.')

    def test_translating_twice_keeps_the_spanish_original(self):
        self._translate('en')
        self._translate('fr', ('Devis groupe', 'Bonjour.'))
        self.wizard.action_restore_original()
        self.assertEqual(self.wizard.body, 'Hola, queremos un menú para 40 personas.')

    def test_ai_failure_leaves_the_text_untouched_and_tells_the_user(self):
        self.wizard.language = 'en'
        with patch(LLM_PATH, return_value=(None, None)), self.assertRaises(UserError):
            self.wizard.action_translate()
        self.assertEqual(self.wizard.body, 'Hola, queremos un menú para 40 personas.')

    def test_malformed_ai_answer_is_not_applied(self):
        self.wizard.language = 'en'
        with patch(LLM_PATH, return_value=({'otra': 'cosa'}, 'groq')), self.assertRaises(UserError):
            self.wizard.action_translate()
        self.assertEqual(self.wizard.subject, 'Presupuesto para grupos')

    def test_without_language_it_asks_to_choose_one(self):
        self.wizard.language = False
        with self.assertRaises(UserError):
            self.wizard.action_translate()

    def test_reopens_the_same_window(self):
        self.wizard.language = 'en'
        with patch(LLM_PATH, return_value=({'asunto': 'A', 'mensaje': 'B'}, 'groq')):
            action = self.wizard.action_translate()
        self.assertEqual(action['res_id'], self.wizard.id)
        self.assertEqual(action['target'], 'new')

    def test_form_has_language_selector_and_buttons(self):
        arch = self.env[WIZARD].get_view(view_type='form')['arch']
        root = etree.fromstring(arch.encode())
        self.assertTrue(root.xpath('//field[@name="language"]'))
        self.assertTrue(root.xpath('//button[@name="action_translate"]'))
        self.assertTrue(root.xpath('//button[@name="action_restore_original"]'))
        notice = root.xpath('//div[@name="translated_notice"]')
        self.assertTrue(notice, 'aviso de revisar la traducción antes de enviar')
        self.assertIn('original_body', notice[0].get('invisible') or '')

    # --- chatter: lo enviado (traducido) y el original en español ---

    def _send_translated(self):
        self.wizard.recipient_ids = [(6, 0, self.line.partner_id.ids)]
        self._translate('en')
        self.wizard.action_send()

    def _sent_emails(self):
        return self.line.message_ids.filtered(lambda m: m.message_type == 'email')

    def _original_notes(self):
        return self.line.message_ids.filtered(lambda m: m.message_type != 'email' and 'Versión original' in (m.body or ''))

    def test_chatter_keeps_the_sent_translation_and_the_spanish_original(self):
        self._send_translated()
        emails = self._sent_emails()
        self.assertTrue(emails)
        self.assertIn('Hello, we would like a menu for 40 people.', emails[0].body)
        notes = self._original_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn('Hola, queremos un menú para 40 personas.', notes.body)
        self.assertIn('Presupuesto para grupos', notes.body)
        self.assertIn('Inglés', notes.body)

    def test_original_note_is_internal_and_not_sent_to_the_recipient(self):
        self._send_translated()
        note = self._original_notes()
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        self.assertFalse(note.partner_ids)

    def test_no_original_note_without_translation(self):
        self.wizard.recipient_ids = [(6, 0, self.line.partner_id.ids)]
        self.wizard.action_send()
        self.assertTrue(self._sent_emails())
        self.assertFalse(self._original_notes())

    def test_search_and_group_chatter_show_translation_and_spanish_original(self):
        self._send_translated()
        for record in (self.line.search_id, self.line.search_id.lead_id):
            bodies = ' '.join(record.message_ids.mapped('body'))
            self.assertIn('Hello, we would like a menu for 40 people.', bodies, record._name)
            self.assertIn('Hola, queremos un menú para 40 personas.', bodies, record._name)
            self.assertIn('Versión original en español', bodies, record._name)

    def test_search_and_group_chatter_without_translation_have_no_original(self):
        self.wizard.recipient_ids = [(6, 0, self.line.partner_id.ids)]
        self.wizard.action_send()
        for record in (self.line.search_id, self.line.search_id.lead_id):
            self.assertNotIn('Versión original', ' '.join(record.message_ids.mapped('body')))

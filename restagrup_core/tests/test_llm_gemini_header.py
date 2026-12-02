# -*- coding: utf-8 -*-
"""La clave de Gemini va en la cabecera `x-goog-api-key` y no en la URL, donde acabaría en logs de proxys y de errores."""
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase, tagged

POST = 'odoo.addons.restagrup_core.models.llm_connector.requests.post'
FAKE_KEY = 'clave-de-prueba-no-real'


@tagged('post_install', '-at_install')
class TestGeminiKeyInHeader(TransactionCase):

    def _answer(self):
        response = MagicMock()
        response.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        response.raise_for_status.return_value = None
        return response

    def test_key_travels_in_a_header_never_in_the_url_or_params(self):
        self.env['ir.config_parameter'].sudo().set_param('restagrup.gemini_api_key', FAKE_KEY)
        with patch(POST, return_value=self._answer()) as post:
            result = self.env['restagrup.llm.connector']._call_gemini('sistema', 'usuario')
        self.assertEqual(result, {'ok': True})
        args, kwargs = post.call_args
        self.assertEqual(kwargs['headers'].get('x-goog-api-key'), FAKE_KEY)
        self.assertNotIn('params', kwargs)
        self.assertNotIn(FAKE_KEY, args[0])
        self.assertNotIn('key=', args[0])

    def test_without_a_key_gemini_is_skipped_without_calling_out(self):
        self.env['ir.config_parameter'].sudo().set_param('restagrup.gemini_api_key', '')
        with patch(POST) as post:
            self.assertIsNone(self.env['restagrup.llm.connector']._call_gemini('sistema', 'usuario'))
        post.assert_not_called()

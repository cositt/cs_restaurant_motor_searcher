# -*- coding: utf-8 -*-
"""Conchita 30/11 (7): los correos a agencias y restaurantes no llevan el botón «Ver Pedido de venta» (lleva a un
CRM al que no pueden entrar) ni la cajita con el resumen del pedido. Los avisos internos no se tocan."""
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTicket3011MailHeader(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Agencia Test', 'email': 'agencia@example.invalid'})
        cls.order = cls.env['sale.order'].create({'partner_id': cls.partner.id})

    def _post(self, message_type, subtype):
        return self.order.message_post(
            body='Hola', subject='Asunto', message_type=message_type, subtype_xmlid=subtype,
            partner_ids=[self.partner.id])

    def _html_sent(self, message):
        mails = self.env['mail.mail'].sudo().search([('mail_message_id', '=', message.id)])
        return ' '.join(mails.mapped('body_html'))

    def test_outgoing_email_has_no_access_button_nor_summary_box(self):
        message = self._post('email', 'mail.mt_comment')
        html = self._html_sent(message)
        self.assertTrue(html, 'el correo debe haberse generado')
        self.assertNotIn('o_mail_notification', html, 'sin cabecera de notificación (botón + resumen)')
        self.assertNotIn(self.order.name + ' -', html, 'sin la cajita «PET… — nombre — importe»')
        self.assertIn('Hola', html)

    def test_internal_comments_keep_the_standard_header(self):
        message = self._post('comment', 'mail.mt_comment')
        context = self.order._notify_by_email_prepare_rendering_context(message)
        self.assertTrue(context['email_notification_allow_header'])

# -*- coding: utf-8 -*-
"""Conchita 30/11 (7): los correos que salen a agencias y restaurantes (message_type «email») no llevan la cabecera
de notificación de Odoo: ni el botón «Ver Pedido de venta» (lleva a un CRM al que no pueden entrar) ni la cajita con
el resumen del pedido («PET… - nombre - importe»). Los comentarios y avisos internos conservan la cabecera estándar."""
from markupsafe import Markup

from odoo import _, models


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _notify_by_email_prepare_rendering_context(self, message, *args, **kwargs):
        render_context = super()._notify_by_email_prepare_rendering_context(message, *args, **kwargs)
        if message.message_type == 'email':
            render_context['email_notification_allow_header'] = False
        return render_context

    def _restagrup_original_mail_html(self):
        """Bloque «Versión original en español» del correo que se envió traducido (vacío si no se tradujo)."""
        original = self.env.context.get('restagrup_original_mail')
        if not original:
            return Markup('')
        return Markup('<p><b>%s</b> (%s)</p><p><b>%s</b></p><p>%s</p>') % (
            _('Versión original en español'), original.get('language') or '', original.get('subject') or '',
            Markup('<br/>').join(Markup.escape(line) for line in (original.get('body') or '').splitlines()))

    def message_post(self, **kwargs):
        """Conchita 30/11 (8): si el correo se tradujo antes de enviarlo, el chatter guarda lo enviado (el correo) y,
        justo debajo, una nota interna con el original en español, para que el equipo lo lea. La nota no se envía."""
        message = super().message_post(**kwargs)
        if message.message_type == 'email' and self.env.context.get('restagrup_original_mail'):
            self.with_context(restagrup_original_mail=False).message_post(
                body=self._restagrup_original_mail_html(), subtype_xmlid='mail.mt_note')
        return message

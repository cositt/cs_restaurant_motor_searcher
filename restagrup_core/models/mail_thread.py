# -*- coding: utf-8 -*-
"""Conchita 30/11 (7): los correos que salen a agencias y restaurantes (message_type «email») no llevan la cabecera
de notificación de Odoo: ni el botón «Ver Pedido de venta» (lleva a un CRM al que no pueden entrar) ni la cajita con
el resumen del pedido («PET… - nombre - importe»). Los comentarios y avisos internos conservan la cabecera estándar."""
from odoo import models


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _notify_by_email_prepare_rendering_context(self, message, *args, **kwargs):
        render_context = super()._notify_by_email_prepare_rendering_context(message, *args, **kwargs)
        if message.message_type == 'email':
            render_context['email_notification_allow_header'] = False
        return render_context

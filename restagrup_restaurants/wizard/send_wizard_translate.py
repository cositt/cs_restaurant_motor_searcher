# -*- coding: utf-8 -*-
"""Conchita 30/11 (8): traducir el correo desde «Revisar y enviar» con la IA que ya usa Restagrup (Groq/Gemini, planes
gratuitos). El texto traducido se queda en la ventana para revisarlo y corregirlo antes de enviar; se puede volver al
original en español. Si el país del destinatario sugiere otro idioma, la ventana lo avisa y ofrece traducir con un clic."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.restagrup_restaurants.models.mail_language import TRANSLATE_LANGUAGES


class RestagrupSendWizardTranslate(models.TransientModel):
    _inherit = 'restagrup.send.wizard'

    language = fields.Selection(
        TRANSLATE_LANGUAGES, string='Traducir a',
        help='Idioma al que traducir el asunto y el mensaje. Se traduce con IA y se puede corregir antes de enviar.')
    original_subject = fields.Char(readonly=True, copy=False)
    original_body = fields.Text(readonly=True, copy=False)
    suggested_language = fields.Selection(
        TRANSLATE_LANGUAGES, compute='_compute_suggested_language',
        help='Idioma que sugiere el país del destinatario (vacío si basta el español).')
    suggested_language_name = fields.Char(compute='_compute_suggested_language')

    @api.depends('recipient_ids', 'menu_partner_id', 'is_multi', 'original_body')
    def _compute_suggested_language(self):
        service = self.env['restagrup.mail.language']
        for wizard in self:
            partner = False if wizard.is_multi else (wizard.recipient_ids[:1] or wizard.menu_partner_id)
            code = service.suggest(partner) if partner and not wizard.original_body else False
            wizard.suggested_language = code
            wizard.suggested_language_name = dict(TRANSLATE_LANGUAGES).get(code, '')

    def _reopen(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Revisar y enviar'), 'res_model': self._name,
            'res_id': self.id, 'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new',
        }

    def _original_mail_context(self):
        """Contexto para que el chatter guarde también el original en español cuando el correo está traducido."""
        self.ensure_one()
        if not self.original_body:
            return {}
        return {'restagrup_original_mail': {
            'subject': self.original_subject, 'body': self.original_body,
            'language': dict(TRANSLATE_LANGUAGES).get(self.language, '')}}

    def action_translate_suggested(self):
        """Acepta la sugerencia: elige el idioma sugerido y traduce."""
        self.ensure_one()
        self.language = self.suggested_language
        return self.action_translate()

    def action_translate(self):
        self.ensure_one()
        if not self.language:
            raise UserError(_('Elige primero el idioma al que traducir.'))
        # La traducción parte siempre del texto original en español, también si se traduce dos veces.
        subject = self.original_subject if self.original_body else self.subject
        body = self.original_body if self.original_body else self.body
        result = self.env['restagrup.mail.language'].translate(subject, body, self.language)
        if not result:
            raise UserError(_('No se ha podido traducir ahora mismo. El texto sigue como estaba: vuelve a intentarlo'
                              ' o escribe la traducción a mano.'))
        values = {'subject': result[0], 'body': result[1]}
        if not self.original_body:
            values.update(original_subject=subject, original_body=body)
        self.write(values)
        return self._reopen()

    def action_restore_original(self):
        self.ensure_one()
        if self.original_body:
            self.write({'subject': self.original_subject, 'body': self.original_body,
                        'original_subject': False, 'original_body': False})
        return self._reopen()

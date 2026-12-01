# -*- coding: utf-8 -*-
import secrets

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

REPORT = 'restagrup_agency_proposal.report_client_comparison'


class RestaurantSearchPortal(models.Model):
    _inherit = 'restagrup.restaurant.search'

    comparison_token = fields.Char(
        string='Token de la comparativa', copy=False, index=True, groups='base.group_user',
        help='Se genera solo cuando se envía la comparativa con enlace de portal.',
    )

    def restagrup_report_header(self):
        """Datos del servicio y de la agencia para la cabecera de la propuesta en PDF (ronda de ajustes 09/11):
        antes solo salía «Sevilla · 50 personas», sin fecha, hora, tipo de servicio ni agencia."""
        self.ensure_one()
        lead, event = self.lead_id, self.event_id
        agency = lead.partner_id.commercial_partner_id if lead.partner_id else lead.partner_id
        contact = lead.partner_id if lead.partner_id and lead.partner_id != agency else False
        hour = event.event_time or 0.0
        return {
            'document': lead.restagrup_doc_number or '',
            'group': lead.name or '',
            'agency': agency.name or lead.partner_name or '',
            'agency_phone': agency.phone or (contact and contact.phone) or lead.phone or '',
            'contact': (contact and contact.name) or lead.contact_name or '',
            'agent': lead.user_id.name or '',
            'city': self.city or event.city or '',
            'date': event.event_date.strftime('%d/%m/%Y') if event.event_date else '',
            'hour': '%02d:%02d' % (int(hour), round((hour % 1) * 60)) if hour else '',
            'service': event.event_type_id.name or '',
            'pax': event.pax or self.min_capacity or 0,
            'pax_text': event.restagrup_pax_text() if event.pax else str(self.min_capacity or 0),
        }

    def _comparison_portal_url(self):
        """Enlace público de la comparativa; crea el token la primera vez y lo reutiliza después."""
        self.ensure_one()
        if not self.comparison_token:
            self.sudo().comparison_token = secrets.token_urlsafe(24)
        base = (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        return '%s/comparativa/%s/%s' % (base, self.id, self.comparison_token)


class ClientComparisonWizard(models.TransientModel):
    _name = 'restagrup.client.comparison.wizard'
    _inherit = ['restagrup.firewall.mixin']
    _description = 'Enviar la comparativa de restaurantes al cliente'

    search_id = fields.Many2one('restagrup.restaurant.search', string='Búsqueda', required=True, readonly=True)
    email_to = fields.Char(string='Para', default=lambda self: self._default_email_to())
    subject = fields.Char(string='Asunto', default=lambda self: self._default_subject())
    body = fields.Text(string='Mensaje', default=lambda self: self._default_body())
    include_portal_link = fields.Boolean(
        string='Incluir enlace de portal', default=True,
        help='Además del PDF, el correo lleva un enlace donde el cliente puede ver la comparativa y elegir.'
             ' Sin marcar, solo se envía el PDF.',
    )

    def _context_search(self):
        return self.env['restagrup.restaurant.search'].browse(self.env.context.get('default_search_id'))

    @api.model
    def _default_email_to(self):
        search = self._context_search()
        return search.lead_id._restagrup_sender_email() if search.lead_id else False

    @api.model
    def _default_subject(self, search=None):
        search = search or self._context_search()
        return _('Comparativa de restaurantes — %s', search.city or search.display_name) if search else False

    @api.model
    def _default_body(self):
        return _(
            'Hola,\n\nTe enviamos la comparativa de los restaurantes que nos han presupuestado,'
            ' con el menú y el precio por persona de cada uno, para que puedas elegir el que mejor te encaje.'
            '\n\nUn saludo,'
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            search = self.env['restagrup.restaurant.search'].browse(vals.get('search_id'))
            if not vals.get('subject'):
                vals['subject'] = self._default_subject(search)
            vals.setdefault('body', self._default_body())
            if 'email_to' not in vals and search.lead_id:
                vals['email_to'] = search.lead_id._restagrup_sender_email()
        return super().create(vals_list)

    def _restagrup_firewall_log_target(self):
        return self.search_id.lead_id

    def _validate(self):
        self.ensure_one()
        if not (self.email_to or '').strip():
            raise UserError(_('Indica el email del cliente al que se envía la comparativa.'))
        if not self.search_id.restagrup_comparison_rows():
            raise UserError(_('Aún no hay presupuestos confirmados que comparar.'))

    def _fw_review_proposal(self):
        search = self.search_id
        options = '\n'.join('• %s — %s € por persona%s%s' % (
            row['name'], formatLang(self.env, row['price_per_person'], digits=2),
            (' (%s)' % row['price_local']) if row.get('price_local') else '',
            (' · %s' % row['menu'].name) if row['menu'] else '')
            for row in search.restagrup_comparison_rows())
        return _(
            'Se enviará a %(email)s la propuesta de %(search)s con estas opciones:\n%(options)s\n\n'
            'Nombres de restaurante visibles: %(visible)s · Enlace de portal: %(portal)s\n'
            'Sin totales: el total llega con la confirmación de reserva.') % {
            'email': (self.email_to or '').strip(), 'search': search.city or search.display_name,
            'options': options, 'visible': _('sí') if search.restaurant_visible else _('no, solo «Opción N»'),
            'portal': _('sí') if self.include_portal_link else _('no')}

    def action_send(self):
        self.ensure_one()
        self._validate()
        return self._restagrup_gated('send_proposal', '_restagrup_do_send')

    def _restagrup_do_send(self):
        self.ensure_one()
        self._validate()
        search = self.search_id
        email_to = (self.email_to or '').strip()
        lead = search.lead_id
        pdf, _kind = self.env['ir.actions.report']._render_qweb_pdf(REPORT, search.ids)
        attachment = self.env['ir.attachment'].create({
            'name': _('Comparativa de restaurantes.pdf'), 'raw': pdf, 'mimetype': 'application/pdf',
            'res_model': lead._name, 'res_id': lead.id,
        })
        lines = [Markup.escape(line) for line in (self.body or '').splitlines()]
        body = Markup('<br/>').join(lines)
        if self.include_portal_link:
            url = search._comparison_portal_url()
            body += Markup('<br/><br/>%s<br/><a href="%s">%s</a>') % (
                _('También puedes verla y elegir online aquí:'), url, url)
        lead.message_post(
            body=body, subject=self.subject, message_type='email', subtype_xmlid='mail.mt_comment',
            email_from=self.env['restagrup.system.mail'].email_from(lead.user_id.email or self.env.user.email),
            email_add_signature=False,  # el texto ya lleva {firma}
            outgoing_email_to=email_to, attachment_ids=[attachment.id],
        )
        lead._restagrup_note_proposal_sent()
        lead._restagrup_advance_to('presupuesto')  # enviada la propuesta, el grupo pasa a Presupuesto
        return {'type': 'ir.actions.act_window_close'}

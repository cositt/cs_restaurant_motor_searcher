# -*- coding: utf-8 -*-
"""Propuesta conjunta desde la petición (PPT de Conchita 2026-11-04, urgente 4): todos los servicios del grupo
en una sola propuesta (correo + PDF + enlace donde la agencia elige un restaurante por servicio) y un único
presupuesto de venta con todos los servicios elegidos. Al cliente se le escribe solo desde la petición."""
import secrets

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

REPORT = 'restagrup_agency_proposal.report_client_comparison'


class CrmLeadProposal(models.Model):
    _inherit = 'crm.lead'

    restagrup_proposal_token = fields.Char(
        string='Token de la propuesta', copy=False, index=True, groups='base.group_user')
    restagrup_proposal_line_ids = fields.Many2many(
        'restagrup.restaurant.search.line', string='Presupuestos recibidos',
        compute='_compute_restagrup_proposal', help='Los restaurantes con presupuesto de cada servicio.')
    restagrup_candidate_menu_ids = fields.Many2many(
        'restagrup.restaurant.menu', string='Menús de los restaurantes candidatos',
        compute='_compute_restagrup_proposal')
    restagrup_proposal_ready = fields.Boolean(compute='_compute_restagrup_proposal')
    restagrup_quote_ready = fields.Boolean(compute='_compute_restagrup_proposal')
    restagrup_has_open_services = fields.Boolean(
        string='Servicios sin cerrar', compute='_compute_restagrup_proposal',
        help='Servicios añadidos en el expediente que aún no tienen presupuesto de venta: siguen su propio proceso'
             ' (propuesta, elegir, presupuesto adicional) sin tocar lo cerrado (reunión 13/11, P7).')

    @api.depends('restagrup_restaurant_search_ids.line_ids.etiqueta',
                 'restagrup_restaurant_search_ids.line_ids.menu_id',
                 'restagrup_restaurant_search_ids.chosen_line_id', 'restagrup_restaurant_search_ids.sale_order_id',
                 'stage_id.restagrup_stage_key')
    def _compute_restagrup_proposal(self):
        Menu = self.env['restagrup.restaurant.menu']
        for lead in self:
            lines = lead.restagrup_restaurant_search_ids.line_ids
            received = lines.filtered(lambda l: l.etiqueta == 'presupuesto_recibido' and l.quote_amount)
            candidates = lines.filtered(lambda l: l.partner_id and l.etiqueta not in ('descartado', 'cancelado'))
            in_file = lead.restagrup_stage_key in ('expediente', 'cerrado')
            open_searches = lead._restagrup_open_searches() if in_file else lead.restagrup_restaurant_search_ids
            lead.restagrup_has_open_services = in_file and bool(open_searches)
            if in_file:
                # En el expediente, lo cerrado con la agencia (notas de Conchita 05/11): el restaurante elegido
                # de cada servicio y su menú; sin menú elegido, los menús de ese restaurante. Y de los servicios
                # añadidos después (sin presupuesto de venta), todos sus presupuestos (reunión 13/11, P7).
                chosen = lead.restagrup_restaurant_search_ids.chosen_line_id
                received = (received & chosen) | received.filtered(lambda l: l.search_id in open_searches)
                menus = chosen.menu_id
                without_menu = chosen.filtered(lambda l: not l.menu_id).partner_id
                if without_menu:
                    menus |= Menu.search([('partner_id', 'in', without_menu.ids)])
                lead.restagrup_proposal_line_ids = received
                lead.restagrup_candidate_menu_ids = menus
            else:
                lead.restagrup_proposal_line_ids = received
                lead.restagrup_candidate_menu_ids = Menu.search([('partner_id', 'in', candidates.partner_id.ids)]) \
                    if candidates else Menu
            lead.restagrup_proposal_ready = bool(received.filtered(lambda l: not l.proposal_hidden))
            lead.restagrup_quote_ready = any(
                search.chosen_line_id and not search.sale_order_id for search in lead.restagrup_restaurant_search_ids)

    # --- servicios de la propuesta ---

    def _restagrup_open_searches(self):
        """Servicios añadidos a un grupo con algo ya cerrado que aún no tienen presupuesto de venta. Sin ningún
        servicio cerrado no hay «abiertos»: es el expediente normal."""
        self.ensure_one()
        searches = self.restagrup_restaurant_search_ids
        if not searches.sale_order_id:
            return searches.browse()
        return searches.filtered(lambda s: not s.sale_order_id)

    def _restagrup_proposal_searches(self):
        """Una búsqueda por servicio, en el orden de los servicios (fecha y hora). En el expediente solo los
        servicios sin cerrar: lo ya confirmado no vuelve a la agencia (reunión 13/11, P7)."""
        self.ensure_one()
        searches = self.restagrup_restaurant_search_ids
        if self.restagrup_stage_key in ('expediente', 'cerrado'):
            searches = self._restagrup_open_searches() or searches
        return searches.sorted(lambda s: (
            s.event_id.event_date or fields.Date.today().replace(year=9999), s.event_id.event_time or 0.0, s.id))

    @api.model
    def _restagrup_service_label(self, search):
        event = search.event_id
        parts = [search.city or event.city or '']
        if event.event_date:
            parts.append(event.event_date.strftime('%d/%m/%Y'))
        if event.event_type_id:
            parts.append(event.event_type_id.name)
        pax = event.pax or search.min_capacity
        if pax:
            parts.append(_('%s personas') % pax)
        return ' · '.join(part for part in parts if part)

    def _restagrup_proposal_sections(self):
        """[{'search', 'label', 'rows'}] para el portal y la revisión antes de enviar."""
        self.ensure_one()
        return [{'search': search, 'label': self._restagrup_service_label(search),
                 'rows': search.restagrup_comparison_rows()} for search in self._restagrup_proposal_searches()]

    def _restagrup_proposal_portal_url(self):
        self.ensure_one()
        if not self.restagrup_proposal_token:
            self.sudo().restagrup_proposal_token = secrets.token_urlsafe(24)
        base = (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        return '%s/propuesta/%s/%s' % (base, self.id, self.restagrup_proposal_token)

    # --- acciones de la petición ---

    def action_open_proposal_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Enviar propuesta a la agencia'),
            'res_model': 'restagrup.lead.proposal.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_lead_id': self.id},
        }

    def action_create_joint_quote(self):
        """Un presupuesto de venta con todos los servicios: cada servicio con su restaurante elegido."""
        self.ensure_one()
        searches = self._restagrup_proposal_searches()
        if not searches:
            raise UserError(_('Este grupo aún no tiene búsquedas de restaurante.'))
        missing = searches.filtered(lambda s: not s.chosen_line_id and not s.sale_order_id)
        if missing:
            raise UserError(_('Elige antes un restaurante para cada servicio. Falta en: %s.') % '; '.join(
                self._restagrup_service_label(search) for search in missing))
        pending = searches.filtered(lambda s: not s.sale_order_id)
        for search in pending:
            result = search.action_create_sale_order()
            if isinstance(result, dict) and result.get('res_model') not in (None, 'sale.order'):
                return result  # falta un paso (confirmar el precio o elegir el menú): se abre y se sigue luego
        # Se abre el presupuesto recién hecho (en el expediente es uno adicional, no el ya confirmado).
        orders = (pending.sale_order_id or searches.sale_order_id).filtered(lambda o: o.state != 'cancel')
        order = orders.sorted('id')[-1:]
        return {
            'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': order.id,
            'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current',
        }


class RestaurantSearchLineOrder(models.Model):
    _inherit = 'restagrup.restaurant.search.line'

    restagrup_search_order_id = fields.Many2one(
        related='search_id.sale_order_id', string='Presupuesto del servicio',
        help='Vacío mientras el servicio sigue abierto (se puede elegir y proponer).')


class LeadProposalWizard(models.TransientModel):
    _name = 'restagrup.lead.proposal.wizard'
    _inherit = ['restagrup.firewall.mixin']
    _description = 'Enviar la propuesta de todos los servicios a la agencia'

    lead_id = fields.Many2one('crm.lead', string='Grupo', required=True, readonly=True)
    email_to = fields.Char(string='Para')
    subject = fields.Char(string='Asunto')
    body = fields.Text(string='Mensaje')
    include_portal_link = fields.Boolean(
        string='Incluir enlace para elegir', default=True,
        help='Además del PDF, un enlace donde la agencia ve la propuesta y elige un restaurante por servicio.')
    show_restaurants = fields.Boolean(
        string='Mostrar los restaurantes', default=True,
        help='Si no se marca, la agencia ve «Opción 1», «Opción 2»… con su menú y su precio, sin el nombre.')

    chosen_warning = fields.Char(string='Ya elegido', compute='_compute_chosen_warning')
    let_agency_choose = fields.Boolean(
        string='Que elija la agencia', default=True,
        help='Ya hay restaurante elegido aquí. Marcado, se quita esa elección al enviar y la agencia elige desde '
             'el enlace; sin marcar, el enlace le muestra lo ya elegido y no podrá cambiarlo.')

    @api.depends('lead_id')
    def _compute_chosen_warning(self):
        for wizard in self:
            chosen = wizard.lead_id.restagrup_restaurant_search_ids.chosen_line_id
            wizard.chosen_warning = _(
                'Ya has elegido %s. Si la agencia tiene que elegir con el enlace, deja marcado «Que elija la agencia».'
            ) % ', '.join(chosen.mapped('name')) if chosen else False

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        lead = self.env['crm.lead'].browse(values.get('lead_id') or self.env.context.get('default_lead_id'))
        if lead:
            values.setdefault('email_to', lead._restagrup_agency_email())
            values.setdefault('subject', self._default_subject_for(lead))
        values.setdefault('body', self._default_body_text(lead))
        return values

    @api.model
    def _default_subject_for(self, lead):
        if not lead:
            return False
        parts = [_('Propuesta de restaurantes'), lead.name, lead._restagrup_locator()]
        return ' — '.join(part for part in parts if part)

    @api.model
    def _default_body_text(self, lead=None):
        """«Hola Erika,» con el nombre del contacto de la agencia si lo hay (ronda 01/12, punto 2) y firmado por el
        comercial asignado a la petición, o por la compañía si no hay (nunca el usuario del cron)."""
        name = ((lead.contact_name or lead.partner_id.name) if lead else '') or ''
        greeting = _('Hola %s,') % name.strip() if name.strip() else _('Hola,')
        signer = (lead.user_id.name if lead else '') or self.env.company.name
        return greeting + _('\n\nTe enviamos la propuesta de restaurantes para vuestro grupo, con el menú y el precio por'
                            ' persona de cada opción, servicio a servicio, para que elijas la que mejor os encaje.'
                            '\n\nUn saludo,') + '\n' + signer

    def _restagrup_firewall_log_target(self):
        return self.lead_id

    def _validate(self):
        self.ensure_one()
        if not (self.email_to or '').strip():
            raise UserError(_('Indica el email de la agencia a la que se envía la propuesta.'))
        sections = self.lead_id._restagrup_proposal_sections()
        if not sections:
            raise UserError(_('Este grupo aún no tiene búsquedas de restaurante.'))
        empty = [section['label'] for section in sections if not section['rows']]
        if empty:
            raise UserError(_('Aún no hay presupuestos confirmados que proponer en: %s.') % '; '.join(empty))

    def _fw_review_proposal(self):
        self.ensure_one()
        blocks = []
        for section in self.lead_id._restagrup_proposal_sections():
            options = '\n'.join('  • %s — %s € por persona%s%s' % (
                row['line'].name, formatLang(self.env, row['price_per_person'], digits=2),
                (' (%s)' % row['price_local']) if row.get('price_local') else '',
                (' · %s' % row['menu'].name) if row['menu'] else '') for row in section['rows'])
            blocks.append('%s\n%s' % (section['label'], options))
        return _(
            'Se enviará a %(email)s la propuesta con estos servicios y opciones:\n\n%(blocks)s\n\n'
            'Nombres de restaurante visibles: %(visible)s · Enlace para elegir: %(portal)s\n'
            'Sin totales: el total llega con el presupuesto.') % {
            'email': (self.email_to or '').strip(), 'blocks': '\n\n'.join(blocks),
            'visible': _('sí') if self.show_restaurants else _('no, solo «Opción N»'),
            'portal': _('sí') if self.include_portal_link else _('no')}

    def action_send(self):
        self.ensure_one()
        self._validate()
        return self._restagrup_gated('send_proposal', '_restagrup_do_send')

    def _restagrup_do_send(self):
        self.ensure_one()
        self._validate()
        lead = self.lead_id
        searches = lead._restagrup_proposal_searches()
        searches.write({'restaurant_visible': self.show_restaurants})
        if self.include_portal_link and self.let_agency_choose:
            chosen = searches.filtered(lambda s: s.chosen_line_id and not s.sale_order_id)
            if chosen:
                chosen.write({'chosen_line_id': False})
                lead.message_post(body=_('Elección quitada al enviar la propuesta: elige la agencia desde el enlace.'))
        pdf, _kind = self.env['ir.actions.report']._render_qweb_pdf(REPORT, searches.ids)
        attachment = self.env['ir.attachment'].create({
            'name': _('Propuesta de restaurantes.pdf'), 'raw': pdf, 'mimetype': 'application/pdf',
            'res_model': lead._name, 'res_id': lead.id,
        })
        body = Markup('<br/>').join(Markup.escape(line) for line in (self.body or '').splitlines())
        if self.include_portal_link:
            url = lead._restagrup_proposal_portal_url()
            body += Markup('<br/><br/>%s<br/><a href="%s">%s</a>') % (
                _('También puedes verla y elegir online aquí:'), url, url)
        lead.message_post(
            body=body, subject=self.subject, message_type='email', subtype_xmlid='mail.mt_comment',
            email_from=self.env['restagrup.system.mail'].email_from(lead.user_id.email or self.env.user.email),
            email_add_signature=False, outgoing_email_to=(self.email_to or '').strip(),
            attachment_ids=[attachment.id],
        )
        lead._restagrup_note_proposal_sent()
        lead._restagrup_advance_to('presupuesto')
        return {'type': 'ir.actions.act_window_close'}

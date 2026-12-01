# -*- coding: utf-8 -*-
import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import formatLang

_logger = logging.getLogger(__name__)

COURSES = [
    ('entrante', 'Entrante'),
    ('principal', 'Principal'),
    ('postre', 'Postre'),
    ('bebida', 'Bebida'),
    ('otro', 'Otro'),
]
MENU_TYPES = [
    ('almuerzo', 'Almuerzo'),
    ('buffet', 'Buffet'),
    ('cena', 'Cena'),
    ('desayuno', 'Desayuno'),
    ('picnic', 'Picnic'),
    ('show', 'Show'),
    ('sin_definir', 'Sin definir'),
]
COURSE_LABELS = dict(COURSES)
COURSE_ORDER = {key: index for index, (key, _label) in enumerate(COURSES)}
# Lo que un menú en texto libre incluye siempre (pan, bebidas, café…), no lo que se elige.
INCLUDED_PATTERN = re.compile(
    r'\b(pan|panes|bebidas?|agua|vinos?|refrescos?|cervezas?|caf[eé]s?|infusi[oó]n(es)?|chupitos?|cava)\b',
    re.IGNORECASE)
# Reunión 12/11 (8.2): el nombre del menú lleva siempre el año («Menú grupos lunes a viernes 2027»).
YEAR_IN_NAME = re.compile(r'\b(19|20)\d{2}\b')


def _format_amount(value):
    """1234.5 -> '1.234,50' (formato español, sin depender del idioma del usuario)."""
    return '{:,.2f}'.format(value or 0.0).replace(',', '_').replace('.', ',').replace('_', '.')


def name_with_season(name, season):
    """El nombre con el año de la temporada al final si no lleva ya un año."""
    name = (name or '').strip()
    if not name or not season or YEAR_IN_NAME.search(name):
        return name
    return '%s %s' % (name, season)


class RestaurantMenu(models.Model):
    _name = 'restagrup.restaurant.menu'
    _description = 'Menú de restaurante'
    _order = 'partner_id, sequence, id'

    name = fields.Char(string='Nombre del menú', required=True)
    partner_id = fields.Many2one(
        'res.partner', string='Restaurante', required=True, index=True, ondelete='cascade',
        domain=[('is_restaurant', '=', True)],
    )
    active = fields.Boolean(string='Activo', default=True)
    sequence = fields.Integer(default=10)
    currency_id = fields.Many2one(
        'res.currency', string='Moneda', required=True, compute='_compute_currency_id', store=True,
        readonly=False, precompute=True, help='La del restaurante: el coste se apunta en lo que cobra él.',
    )
    company_currency_id = fields.Many2one(
        'res.currency', string='Moneda de venta', compute='_compute_company_currency_id')
    is_foreign_currency = fields.Boolean(string='Otra moneda', compute='_compute_company_currency_id')
    exchange_rate = fields.Float(
        string='Cambio (€ por unidad)', digits=(16, 6), copy=False,
        help='Lo que vale en euros 1 unidad de la moneda del restaurante, con el cambio del Banco Central Europeo'
             ' del día en que se pulsó «Convertir a euros».',
    )
    rate_date = fields.Date(string='Fecha del cambio', copy=False)
    cost_price_eur = fields.Monetary(
        string='Coste en euros', currency_field='company_currency_id', compute='_compute_cost_price_eur',
        store=True, help='El coste pasado a euros con el cambio guardado. Sin cambio, 0: hay que convertirlo.',
    )
    partner_city = fields.Char(related='partner_id.city', string='Población')
    season = fields.Integer(
        string='Temporada', required=True, index=True,
        default=lambda self: fields.Date.context_today(self).year,
        help='Año de la temporada del menú (2025, 2026…). Sirve para no ofrecer menús antiguos: se filtra por'
             ' población y temporada, como «Sevilla 25» en el CRM actual.',
    )
    menu_type = fields.Selection(MENU_TYPES, string='Tipo de menú', default='sin_definir', required=True)
    cost_price = fields.Monetary(
        string='Precio coste', currency_field='currency_id',
        help='Lo que cobra el restaurante por persona.',
    )
    sale_price = fields.Monetary(
        string='Precio venta', currency_field='company_currency_id', compute='_compute_sale_price', store=True,
        readonly=False, help='Precio por persona al cliente. Sale solo del coste y el margen del restaurante,'
                             ' pero se puede escribir el que se quiera.',
    )
    profit_percent = fields.Float(
        string='% beneficio', compute='_compute_profit_percent', digits=(16, 2),
        help='Beneficio sobre el coste con los precios actuales.',
    )
    min_pax = fields.Integer(string='Mínimo de comensales')
    max_pax = fields.Integer(string='Capacidad (máx. comensales)')
    drinks_included = fields.Boolean(string='Bebidas incluidas')
    drinks_description = fields.Char(string='Bebidas')
    description = fields.Text(
        string='Descripción (texto)',
        help='El menú tal cual lo envía el restaurante. Si se rellena, es lo que sale en propuestas y documentos;'
             ' si no, salen los platos de abajo.',
    )
    notes = fields.Text(string='Observaciones')
    line_ids = fields.One2many('restagrup.restaurant.menu.line', 'menu_id', string='Platos', copy=True)
    display_text = fields.Text(string='Texto del menú', compute='_compute_display_text')
    price_summary = fields.Char(
        string='Precio', compute='_compute_price_summary',
        help='Coste en la moneda del restaurante (con su nombre), el mismo en euros y la venta.',
    )

    @api.constrains('partner_id')
    def _check_partner_is_restaurant(self):
        for menu in self:
            if not menu.partner_id.is_restaurant:
                raise ValidationError(_('"%s" no está marcado como restaurante.', menu.partner_id.display_name))

    @api.depends('partner_id.restaurant_currency_code')
    def _compute_currency_id(self):
        exchange = self.env['restagrup.exchange']
        for menu in self:
            menu.currency_id = exchange.currency_by_code(menu.partner_id.restaurant_currency_code or 'EUR')

    @api.depends('currency_id')
    def _compute_company_currency_id(self):
        company_currency = self.env.company.currency_id
        for menu in self:
            menu.company_currency_id = company_currency
            menu.is_foreign_currency = bool(menu.currency_id) and menu.currency_id != company_currency

    @api.depends('cost_price', 'currency_id', 'exchange_rate')
    def _compute_cost_price_eur(self):
        for menu in self:
            if menu.is_foreign_currency:
                menu.cost_price_eur = round(menu.cost_price * menu.exchange_rate, 2)
            else:
                menu.cost_price_eur = menu.cost_price

    @api.depends('cost_price_eur', 'partner_id.restaurant_margin_custom', 'partner_id.restaurant_margin_percent',
                 'partner_id.country_id')
    def _compute_sale_price(self):
        pricing = self.env['restagrup.pricing']
        for menu in self:
            menu.sale_price = round(pricing.apply_margin(menu.cost_price_eur, partner=menu.partner_id), 2)

    @api.depends('cost_price_eur', 'sale_price')
    def _compute_profit_percent(self):
        for menu in self:
            cost = menu.cost_price_eur
            menu.profit_percent = round((menu.sale_price - cost) / cost * 100, 2) if cost else 0.0

    def action_convert_to_eur(self):
        """«Convertir a euros», como en el CRM de Restagrup: cambio del día del BCE y precio de venta con el margen."""
        foreign = self.filtered('is_foreign_currency')
        if not foreign:
            return True
        exchange = self.env['restagrup.exchange']
        exchange.refresh_rates(foreign.currency_id)
        today = fields.Date.context_today(self)
        for menu in foreign:
            rate = exchange.eur_per_unit(menu.currency_id)
            if not rate:
                raise UserError(_('El Banco Central Europeo no publica el cambio de %s.', menu.currency_id.name))
            # Al cambiar el coste en euros se recalcula el precio de venta con el margen del restaurante.
            menu.write({'exchange_rate': rate, 'rate_date': today})
        return True

    @api.constrains('season')
    def _check_season(self):
        for menu in self:
            if not 2000 <= menu.season <= 2100:
                raise ValidationError(_('La temporada es el año completo (por ejemplo 2026), no su abreviatura.'))

    @api.constrains('cost_price', 'sale_price')
    def _check_price(self):
        for menu in self:
            if menu.cost_price < 0 or menu.sale_price < 0:
                raise ValidationError(_('Los precios no pueden ser negativos.'))

    @api.constrains('min_pax', 'max_pax')
    def _check_pax(self):
        for menu in self:
            if menu.min_pax and menu.max_pax and menu.min_pax > menu.max_pax:
                raise ValidationError(_('El mínimo de comensales no puede superar al máximo.'))

    @api.depends(
        'name', 'sale_price', 'drinks_included', 'drinks_description', 'notes', 'description',
        'line_ids.course', 'line_ids.name', 'line_ids.allergens', 'line_ids.sequence',
    )
    def _compute_display_text(self):
        for menu in self:
            menu.display_text = menu._render_text()

    @api.depends('cost_price', 'currency_id', 'exchange_rate', 'cost_price_eur', 'sale_price')
    def _compute_price_summary(self):
        for menu in self:
            menu.price_summary = menu._build_price_summary()

    cost_price_label = fields.Char(
        string='Coste con su moneda', compute='_compute_cost_price_label',
        help='El coste por persona con el símbolo de su moneda («20,00 £»), aunque la moneda esté archivada.')

    @api.depends('cost_price', 'currency_id')
    def _compute_cost_price_label(self):
        for menu in self:
            currency = menu.currency_id
            symbol = currency.symbol or currency.name or '€'
            menu.cost_price_label = '%s %s' % (_format_amount(menu.cost_price), symbol)

    @api.depends('name', 'menu_type', 'cost_price', 'currency_id', 'exchange_rate', 'cost_price_eur', 'sale_price',
                 'line_ids')
    @api.depends_context('restagrup_menu_detail')
    def _compute_display_name(self):
        """Con `restagrup_menu_detail` (el desplegable de «Registrar menú») el nombre lleva tipo, precio y nº de
        platos: varios menús del mismo restaurante se llaman casi igual y no se distinguían (ronda 01/12, punto 1)."""
        super()._compute_display_name()
        if not self.env.context.get('restagrup_menu_detail'):
            return
        for menu in self:
            parts = [menu.name or '']
            if menu.menu_type and menu.menu_type != 'sin_definir':
                parts.append(dict(MENU_TYPES)[menu.menu_type])
            parts.append(menu._build_price_summary())
            if menu.sale_price:
                parts.append(_('Venta %s €', _format_amount(menu.sale_price)))
            if menu.line_ids:
                parts.append(_('%s platos', len(menu.line_ids)))
            menu.display_name = ' · '.join(parts)

    def _build_price_summary(self):
        """«Coste 20,00 GBP (= 25,00 €)»: la moneda local con su nombre y los euros al lado. La venta ya sale en su campo."""
        self.ensure_one()
        if not self.is_foreign_currency:
            return _('Coste %(cost)s €', cost=_format_amount(self.cost_price))
        local = '%s %s' % (_format_amount(self.cost_price), self.currency_id.name)
        if not self.exchange_rate:
            return _('Coste %(local)s (sin convertir a euros)', local=local)
        return _('Coste %(local)s (= %(eur)s €)', local=local, eur=_format_amount(self.cost_price_eur))

    def action_preview_dishes(self):
        """El «ojo»: nombre, precio y platos del menú en una ventana, sin salir de la lista."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new',
            'views': [(self.env.ref('restagrup_restaurants.view_restaurant_menu_preview_form').id, 'form')],
        }

    def _render_text_for_restaurant(self):
        """Texto del menú para escribir al propio restaurante: con su precio (el de coste), nunca el nuestro."""
        self.ensure_one()
        text = self._render_text(with_price=False)
        if self.cost_price:
            text += '\n' + _('Precio %(price)s %(symbol)s', price=formatLang(self.env, self.cost_price, digits=2),
                               symbol=self.currency_id.symbol or '')
        return text

    @api.model_create_multi
    def create(self, vals_list):
        default_season = fields.Date.context_today(self).year
        menus = super().create([
            dict(vals, name=name_with_season(vals['name'], vals.get('season') or default_season))
            if vals.get('name') else vals
            for vals in vals_list])
        menus._restagrup_auto_convert()
        return menus

    def write(self, vals):
        if vals.get('name'):
            for menu in self:
                super(RestaurantMenu, menu).write(
                    dict(vals, name=name_with_season(vals['name'], vals.get('season') or menu.season)))
        else:
            super().write(vals)
        if 'cost_price' in vals or 'partner_id' in vals:
            self._restagrup_auto_convert()
        return True

    def _restagrup_auto_convert(self):
        """Reunión 01/12: un menú en otra moneda se pasa a euros solo, con el último cambio guardado (o el del BCE si
        aún no hay). Si el BCE no responde el menú se guarda igual y se queda sin convertir (el cron diario trae el
        cambio y «Convertir a euros» sigue ahí)."""
        pending = self.filtered(lambda m: m.is_foreign_currency and m.cost_price and not m.exchange_rate)
        if not pending:
            return
        exchange = self.env['restagrup.exchange']
        today = fields.Date.context_today(self)
        for currency in pending.currency_id:
            if not exchange.eur_per_unit(currency):
                try:
                    exchange.refresh_rates(currency)
                except UserError:
                    _logger.warning('Sin cambio del BCE para %s: los menús se quedan sin convertir.', currency.name)
        for menu in pending:
            rate = exchange.eur_per_unit(menu.currency_id)
            if rate:
                menu.write({'exchange_rate': rate, 'rate_date': today})

    @api.model
    def _restagrup_add_season_to_names(self):
        """Pone el año a los menús que ya existían sin él (migración de la reunión 12/11, 8.2)."""
        menus = self.with_context(active_test=False).search([])
        for menu in menus.filtered(lambda m: not YEAR_IN_NAME.search(m.name or '')):
            menu.name = name_with_season(menu.name, menu.season)
        return True

    def _restagrup_dish_lines(self):
        """Platos en orden de carta, sin las bebidas que ya nombra «Bebidas» (reunión 12/11, 7.2: «refresco» salía
        como plato de tipo Bebida y otra vez en «Bebidas: refresco»)."""
        self.ensure_one()
        drinks = self.drinks_description or ''
        return self.line_ids.filtered(
            lambda l: not (l.course == 'bebida' and drinks
                           and re.search(r'\b%s\b' % re.escape(l.name.strip()), drinks, re.IGNORECASE))
        ).sorted(lambda l: (COURSE_ORDER.get(l.course, len(COURSE_ORDER)), l.sequence, l.id))

    def _always_included(self):
        """Lo que el menú lleva siempre, elija lo que elija la agencia: pan, bebidas, café… (ronda 11/11: la proforma
        con los platos elegidos no debe perderlo). Con platos detallados: los de tipo Bebida y Otro y el texto de
        bebidas. Con el menú en texto libre: las líneas que hablan de pan, bebidas o café."""
        self.ensure_one()
        description = (self.description or '').strip()
        if description:
            return [line.strip() for line in description.splitlines()
                    if line.strip() and INCLUDED_PATTERN.search(line)]
        items = ['- %s' % line.name for line in self._restagrup_dish_lines() if line.course in ('bebida', 'otro')]
        if self.drinks_description or self.drinks_included:
            items.append(_('Bebidas: %s', self.drinks_description or _('incluidas')))
        return items

    def _render_text(self, with_price=True):
        """Texto plano del menú. Lleva el precio de VENTA (nunca el coste del restaurante). `with_price=False`
        para las propuestas, donde el precio lo pone la propia comparativa."""
        self.ensure_one()
        header = menu_name = self.name or ''
        if with_price and self.sale_price:
            header = _('%(name)s — %(price)s %(symbol)s por persona', name=menu_name,
                       price=formatLang(self.env, self.sale_price, digits=2),
                       symbol=self.company_currency_id.symbol or '')
        parts = [header]
        description = (self.description or '').strip()
        if description:
            parts.append(description)
        lines = [] if description else self._restagrup_dish_lines()
        current = None
        for line in lines:
            if line.course != current:
                current = line.course
                parts.append('%s:' % COURSE_LABELS.get(current, current))
            dish = '- %s' % line.name
            if line.allergens:
                dish += _(' (alérgenos: %s)', line.allergens)
            parts.append(dish)
        # Con descripción en texto, las bebidas ya suelen venir en ella: solo se añaden si se detallaron aparte.
        if self.drinks_description or (self.drinks_included and not description):
            parts.append(_('Bebidas: %s', self.drinks_description or _('incluidas')))
        if self.notes:
            parts.append(self.notes)
        return '\n'.join(parts)


class RestaurantMenuLine(models.Model):
    _name = 'restagrup.restaurant.menu.line'
    _description = 'Plato de un menú de restaurante'
    _order = 'course_rank, sequence, id'

    menu_id = fields.Many2one('restagrup.restaurant.menu', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    course = fields.Selection(COURSES, string='Tipo', required=True, default='principal')
    name = fields.Char(string='Plato', required=True)
    allergens = fields.Char(string='Alérgenos')
    course_rank = fields.Integer(compute='_compute_course_rank', store=True)

    @api.depends('course')
    def _compute_course_rank(self):
        for line in self:
            line.course_rank = COURSE_ORDER.get(line.course, len(COURSE_ORDER))

# -*- coding: utf-8 -*-
import json
import logging
import time
from datetime import timedelta
from urllib.parse import quote

import requests
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

from .restaurant_menu import _format_amount

_logger = logging.getLogger(__name__)

GOOGLE_PLACES_TEXTSEARCH_URL = 'https://maps.googleapis.com/maps/api/place/textsearch/json'
GOOGLE_PLACES_NEARBYSEARCH_URL = 'https://maps.googleapis.com/maps/api/place/nearbysearch/json'
GOOGLE_PLACES_DETAILS_URL = 'https://maps.googleapis.com/maps/api/place/details/json'
GOOGLE_GEOCODE_URL = 'https://maps.googleapis.com/maps/api/geocode/json'
# Radio de Nearby Search alrededor del punto geocodificado (calle + CP + ciudad) --
# pensado para acotar a un barrio/código postal concreto, no a la ciudad entera.
GOOGLE_PLACES_SEARCH_RADIUS_METERS = 3000
# Tope propio: hasta 2 páginas (40 resultados) por búsqueda. Google permite hasta 3
# (60, su tope duro), pero cada página extra es una llamada facturable más y obliga a
# esperar ~2s a que el next_page_token esté listo -- 2 páginas es el punto medio que se
# decidió entre resultados y coste/tiempo de espera.
GOOGLE_PLACES_MAX_PAGES = 2
GOOGLE_PLACES_NEXT_PAGE_DELAY = 2
# Google no da un tiempo fijo de activación del next_page_token -- 2s a veces no basta
# y devuelve INVALID_REQUEST. Se reintenta esperando cada vez un poco más (2s, 3s, 4s,
# 5s) antes de rendirse -- hasta ~14s extra en el peor caso.
GOOGLE_PLACES_NEXT_PAGE_MAX_RETRIES = 4

PRICE_LEVEL_SELECTION = [('1', '€'), ('2', '€€'), ('3', '€€€'), ('4', '€€€€')]

EXTRACT_QUOTE_SYSTEM_PROMPT = """\
Eres un asistente que lee la respuesta de un restaurante a una petición de presupuesto
para un grupo. Devuelve SOLO un objeto JSON, sin texto adicional, con estas claves
exactas: "precio_persona" (número en euros -- el precio por persona que ofrece el
restaurante, si propone un único precio o un único menú; null si ofrece varios menús con
precios distintos o no da precio por persona), "importe" (número en euros -- el precio
total del grupo si lo indica expresamente, o null si no aparece), "notas" (string corto con condiciones relevantes mencionadas --
fecha alternativa, aforo distinto, política de cancelación, depósito -- o null si no
hay nada relevante), "menus" (lista de los menús que describe el restaurante, en el
texto o en los adjuntos; lista vacía si no describe ninguno). Cada menú es un objeto con:
"nombre" (string o null), "tipo" (uno de "almuerzo", "cena", "desayuno", "buffet",
"picnic", "show", o null), "precio_persona" (número en euros por persona o null),
"bebidas" (string con las bebidas incluidas o null), "platos" (lista de objetos
{"tipo": uno de "entrante", "principal", "postre", "bebida", "otro"; "nombre": string}),
"min_comensales" (entero o null), "max_comensales" (entero o null).
Además "iva_incluido": false si el restaurante dice que sus precios son sin IVA o «+ IVA» / «IVA no
incluido»; true si dice que llevan el IVA incluido; null si no lo dice. Copia los precios tal cual los da el
restaurante, sin sumar ni quitar IVA.
Si un dato no aparece claramente en el texto, pon null -- nunca lo inventes."""

# Reunión 12/11 (4.5): los precios se trabajan siempre con IVA; si el restaurante los da «+ IVA», se suma el de
# hostelería.
RESTAURANT_VAT_RATE = 0.10

QUOTE_DONE_ETIQUETAS = ('solicitado', 'presupuesto_recibido')
ETIQUETA_SELECTION = [
    ('visto', 'Visto'),
    ('interesado', 'Interesado'),
    ('solicitado', 'Solicitado'),
    ('presupuesto_recibido', 'Presupuesto recibido'),
    ('descartado', 'Descartado'),
    ('cancelado', 'Cancelado'),
]

PIPELINE_STAGE_SELECTION = [
    ('searching', 'Buscando'),
    ('quotes_requested', 'Presupuestos pedidos'),
    ('quotes_received', 'Presupuestos recibidos'),
    ('chosen', 'Elegido'),
]

# Antigüedad a partir de la cual una petición de presupuesto "solicitado" se marca
# como colgada en el kanban -- aviso visual, no bloquea nada.
# Índice de date.weekday() -> código del selection de res.partner.restaurant_closed_weekday, y el plural
# con el que se nombra el día en el aviso («Cierra los lunes», «Cierra los sábados»).
WEEKDAY_CODES = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
WEEKDAY_PLURALS = {
    'mon': 'lunes', 'tue': 'martes', 'wed': 'miércoles', 'thu': 'jueves', 'fri': 'viernes',
    'sat': 'sábados', 'sun': 'domingos',
}
QUOTE_STALE_DAYS = 3
REPLY_EXCERPT_CHARS = 300
def _format_hour(value):
    """14.5 → «14:30»."""
    hours, minutes = divmod(round(value * 60), 60)
    return '%02d:%02d' % (hours, minutes)


QUOTE_REMINDER_DEFAULT_TEXT = (
    'Hola,\n\nOs escribimos de %(company)s: hace unos días os pedimos presupuesto para un'
    ' evento y todavía no hemos recibido respuesta. ¿Podríais enviárnoslo o decirnos si no'
    ' os es posible?\n\nGracias.'
)

SORT_BY_SELECTION = [
    ('default', 'Por defecto'),
    ('rating_desc', 'Mejor valorados'),
    ('price_asc', 'Precio: más barato primero'),
    ('price_desc', 'Precio: más caro primero'),
    ('capacity_desc', 'Mayor aforo'),
    ('name_asc', 'Nombre (A-Z)'),
]

# Campo booleano del wizard -> (tipo de Google Places, texto para el query de fallback).
# Google no deja pedir varios "type" en una sola llamada -- cada tipo marcado dispara su
# propia búsqueda (Nearby Search o, si falló el geocoding, Text Search), y luego se
# deduplica por place_id porque un mismo sitio puede tener varios tipos a la vez en
# Google (p.ej. un bar de tapas suele venir marcado como 'bar', no 'restaurant').
GOOGLE_PLACE_TYPE_FIELDS = [
    ('search_type_restaurant', 'restaurant', 'restaurantes'),
    ('search_type_bar', 'bar', 'bares'),
    ('search_type_cafe', 'cafe', 'cafeterías'),
    ('search_type_fastfood', 'meal_takeaway', 'comida rápida'),
]


class RestaurantSearch(models.Model):
    _name = 'restagrup.restaurant.search'
    _inherit = ['mail.thread']
    _description = 'Búsqueda de restaurantes para un grupo'
    _order = 'create_date desc'
    _rec_name = 'display_name'

    lead_id = fields.Many2one(
        'crm.lead', string='Grupo', required=True, ondelete='cascade', index=True,
        help='La oportunidad o petición de grupo para la que se buscan restaurantes.',
    )
    display_name = fields.Char(string='Nombre', compute='_compute_display_name', store=True)
    event_id = fields.Many2one(
        'restagrup.lead.event', string='Servicio', ondelete='set null', index=True, copy=False,
        help='Evento del grupo (comida, cena…) para el que se hace esta búsqueda.',
    )
    city = fields.Char(string='Ciudad', required=True)
    street = fields.Char(string='Calle', help='Opcional -- afina la geolocalización de Google.')
    zip = fields.Char(
        string='Código postal',
        help='Opcional -- afina tanto la geolocalización de Google como el match con'
             ' restaurantes ya guardados en Odoo.',
    )
    min_capacity = fields.Integer(string='Aforo mínimo')
    require_bus_parking = fields.Boolean(string='Con parking de autobús')
    cuisine_type = fields.Char(string='Tipo de cocina')
    max_price_level = fields.Selection(selection=PRICE_LEVEL_SELECTION, string='Precio máximo')
    search_type_restaurant = fields.Boolean(string='Restaurantes', default=True)
    search_type_bar = fields.Boolean(
        string='Bares / tascas', default=True,
        help='Google clasifica muchas tascas y bares de tapas como "bar", no como'
             ' "restaurant" -- sin esto se quedan fuera aunque sean válidos para el grupo.',
    )
    search_type_cafe = fields.Boolean(string='Cafeterías', default=False)
    search_type_fastfood = fields.Boolean(string='Comida rápida', default=False)
    notes = fields.Text(string='Notas de la búsqueda')
    user_id = fields.Many2one('res.users', string='Buscado por', default=lambda self: self.env.user)
    restaurant_name = fields.Char(
        string='Buscar restaurante por nombre',
        help='Opcional: solo los restaurantes cuyo nombre contenga este texto (en Odoo y en Google).',
    )
    chosen_line_id = fields.Many2one(
        'restagrup.restaurant.search.line', string='Restaurante elegido',
        domain="[('search_id', '=', id)]", copy=False,
    )
    line_ids = fields.One2many('restagrup.restaurant.search.line', 'search_id', string='Resultados')
    line_count = fields.Integer(string='Nº resultados', compute='_compute_line_count')
    quoted_line_ids = fields.One2many(
        'restagrup.restaurant.search.line', 'search_id', string='Presupuestos',
        compute='_compute_quoted_line_ids',
        help='Solo los restaurantes que han enviado presupuesto (registrado o propuesto por la IA'
             ' y pendiente de confirmar), del más barato al más caro.',
    )
    sort_by = fields.Selection(
        selection=SORT_BY_SELECTION, string='Ordenar por', default='default',
        help='Reordena las tarjetas de resultados. No afecta a los datos, solo al orden en que se muestran.',
    )
    active = fields.Boolean(string='Activo', default=True)
    pipeline_stage = fields.Selection(
        selection=PIPELINE_STAGE_SELECTION, string='Estado', compute='_compute_pipeline_stage',
        store=True, default='searching',
        help='Se calcula solo a partir de las etiquetas de los resultados y del'
             ' restaurante elegido -- no es editable a mano.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        searches = super().create(vals_list)
        searches.lead_id._restagrup_review_extraction()
        return searches

    @api.depends('city', 'zip', 'min_capacity', 'event_id.event_type_id', 'event_id.event_date',
                 'event_id.event_time')
    def _compute_display_name(self):
        """Día primero (ronda de ajustes 09/11): «15/12 21:00 · Cena · Sevilla · 40 pax», para ver la propuesta
        por días."""
        for search in self:
            location = search.city or _('Sin ciudad')
            if search.zip:
                location = f'{location} {search.zip}'
            event = search.event_id
            parts = []
            if event.event_date:
                when = event.event_date.strftime('%d/%m')
                if event.event_time:
                    when += ' %02d:%02d' % divmod(round(event.event_time * 60), 60)
                parts.append(when)
            if event.event_type_id:
                parts.append(event.event_type_id.name)
            parts.append(location)
            if search.min_capacity:
                parts.append(_('%s pax') % search.min_capacity)
            search.display_name = ' · '.join(parts)

    @api.depends('line_ids')
    def _compute_line_count(self):
        for search in self:
            search.line_count = len(search.line_ids)

    @api.depends('line_ids.etiqueta', 'line_ids.quote_amount')
    def _compute_quoted_line_ids(self):
        for search in self:
            quoted = search.line_ids.filtered(
                lambda line: line.quote_amount and line.etiqueta in ('presupuesto_recibido', 'solicitado')
            )
            search.quoted_line_ids = quoted.sorted('quote_amount')

    @api.depends('chosen_line_id', 'line_ids.etiqueta')
    def _compute_pipeline_stage(self):
        for search in self:
            etiquetas = search.line_ids.mapped('etiqueta')
            if search.chosen_line_id:
                search.pipeline_stage = 'chosen'
            elif 'presupuesto_recibido' in etiquetas:
                search.pipeline_stage = 'quotes_received'
            elif 'solicitado' in etiquetas:
                search.pipeline_stage = 'quotes_requested'
            else:
                search.pipeline_stage = 'searching'

    @api.onchange('lead_id')
    def _onchange_lead_id(self):
        if self.lead_id and not self.city:
            self.city = self.lead_id.restagrup_city
        if self.lead_id and not self.min_capacity:
            self.min_capacity = self.lead_id.restagrup_pax

    def _sort_key_for(self, sort_by):
        if sort_by == 'default':
            return (lambda line: line.default_sequence), False
        if sort_by == 'rating_desc':
            return (lambda line: line.rating or 0), True
        if sort_by == 'price_asc':
            # (sin precio conocido, precio) -- así lo desconocido siempre va al final.
            return (lambda line: (not line.price_level, int(line.price_level or 0))), False
        if sort_by == 'price_desc':
            return (lambda line: (not line.price_level, -int(line.price_level or 0))), False
        if sort_by == 'capacity_desc':
            return (lambda line: line.capacity or 0), True
        if sort_by == 'name_asc':
            return (lambda line: (line.name or '').lower()), False
        return None, False

    def action_apply_sort(self):
        """Reordena de verdad en base de datos (no vale hacerlo solo en un onchange:
        Odoo descarta esos cambios de las líneas al terminar el onchange). Sin devolver
        una acción, el cliente web recarga solo el registro actual -- el kanban vuelve a
        pedir los datos ya en el nuevo orden (_order = 'sequence, id' del modelo de
        línea) sin apilar una entrada nueva en el breadcrumb."""
        self.ensure_one()
        key, reverse = self._sort_key_for(self.sort_by)
        if key and self.line_ids:
            for index, line in enumerate(sorted(self.line_ids, key=key, reverse=reverse)):
                line.sequence = (index + 1) * 10

    def action_search(self):
        self.ensure_one()
        existing_partner_ids = set(self.line_ids.filtered(lambda l: l.source == 'partner').mapped('partner_id.id'))
        existing_place_ids = set(self.line_ids.mapped('google_place_id')) - {False}
        next_sequence = (max(self.line_ids.mapped('sequence')) + 10) if self.line_ids else 10

        new_lines = []
        for partner in self._search_partners():
            if partner.id in existing_partner_ids:
                continue
            new_lines.append(self._partner_to_line_vals(partner, next_sequence))
            next_sequence += 10

        for candidate in self._search_google(existing_place_ids):
            new_lines.append(dict(candidate, sequence=next_sequence, default_sequence=next_sequence))
            next_sequence += 10

        if new_lines:
            self.env['restagrup.restaurant.search.line'].create(new_lines)
        else:
            self.message_post_if_exists(_('Buscar restaurantes: sin resultados nuevos.'))
        self._restagrup_name_matches_first()

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'restagrup.restaurant.search',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _restagrup_name_matches_first(self):
        """Con «Buscar restaurante por nombre», lo que coincide sube arriba del todo: si no, al volver a buscar
        quedaba detrás de los resultados anteriores y no se veía (ronda de ajustes 11/11)."""
        needle = (self.restaurant_name or '').strip().lower()
        if not needle or not self.line_ids:
            return
        matches = self.line_ids.filtered(lambda line: needle in (line.name or '').lower())
        top = min(self.line_ids.mapped('sequence'))
        for offset, line in enumerate(matches.sorted('sequence'), start=1):
            line.sequence = top - len(matches) - 1 + offset

    def action_open_lead(self):
        """Vuelve a la petición del grupo."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'crm.lead', 'res_id': self.lead_id.id,
            'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current',
        }

    def action_view_on_map(self):
        """Mapa propio (Leaflet + OpenStreetMap, sin coste) con TODOS los resultados
        que tengan coordenadas -- a diferencia de la vista <map> nativa de Odoo, no
        depende de que el resultado esté guardado como contacto (Google Places ya
        da lat/lng en la propia respuesta de búsqueda, gratis)."""
        self.ensure_one()
        if not self.line_ids.filtered(lambda l: l.latitude and l.longitude):
            raise UserError(_(
                'Ningún resultado tiene coordenadas todavía. Los candidatos de'
                ' Google las traen solos al buscar; los que vinieran de un'
                ' contacto guardado sin geocodificar, no.'
            ))
        return {
            'type': 'ir.actions.client',
            'tag': 'restagrup_restaurant_map',
            'name': _('%s — en el mapa') % self.display_name,
            'target': 'current',
            'params': {'search_id': self.id},
        }

    def message_post_if_exists(self, body):
        """Deja constancia de un suceso de la búsqueda en su propio chatter (donde se ve
        todo lo de este grupo: peticiones, respuestas, elecciones...) y en el del lead,
        que resume la historia del grupo para quien no abra la búsqueda."""
        for search in self:
            search.message_post(body=body, subtype_xmlid='mail.mt_note')
            if search.lead_id:
                # sudo: un lead de correo llega sin comercial y la regla "solo mis leads" impediría anotar
                # a cualquier otro comercial; el autor sigue siendo quien actúa.
                search.lead_id.sudo().message_post(body=body)

    def _full_address_text(self):
        """Dirección completa a partir de los campos independientes -- vacía si no
        se rellenó ninguno."""
        return ', '.join(part for part in (self.street, self.zip, self.city) if part)

    def _search_partners(self):
        domain = [('is_restaurant', '=', True)]
        if self.city:
            domain.append(('city', 'ilike', self.city))
        if self.zip:
            domain.append(('zip', 'ilike', self.zip))
        if self.street:
            domain.append(('street', 'ilike', self.street))
        # Sin dato (aforo 0, nivel de precio vacío) no se descarta: sale y lo valora quien busca (ronda 11/11:
        # «El 3 de Oro», dado de alta a mano sin aforo, no salía nunca).
        if self.min_capacity:
            domain += ['|', ('restaurant_capacity', '=', 0), ('restaurant_capacity', '>=', self.min_capacity)]
        if self.require_bus_parking:
            domain.append(('restaurant_bus_parking', '=', True))
        if self.cuisine_type:
            domain.append(('restaurant_cuisine_type', 'ilike', self.cuisine_type))
        if self.max_price_level:
            domain += ['|', ('restaurant_price_level', '=', False),
                       ('restaurant_price_level', '<=', self.max_price_level)]
        if self.restaurant_name:
            domain.append(('name', 'ilike', self.restaurant_name.strip()))
        return self.env['res.partner'].search(domain, order='name')

    def _partner_to_line_vals(self, partner, sequence):
        return {
            'search_id': self.id,
            'sequence': sequence,
            'default_sequence': sequence,
            'source': 'partner',
            'name': partner.name,
            'address': partner.street or '',
            'phone': partner.phone or '',
            'email': partner.email or '',
            'rating': partner.restaurant_google_rating,
            'review_count': partner.restaurant_google_review_count,
            'google_place_id': partner.restaurant_google_place_id,
            'partner_id': partner.id,
            'cuisine_type': partner.restaurant_cuisine_type,
            'price_level': partner.restaurant_price_level,
            'capacity': partner.restaurant_capacity,
            'bus_parking': partner.restaurant_bus_parking,
            'suitable_corporate': partner.restaurant_suitable_corporate,
            'suitable_school': partner.restaurant_suitable_school,
            'suitable_family': partner.restaurant_suitable_family,
            'internal_notes': partner.restaurant_internal_notes,
            'latitude': partner.partner_latitude,
            'longitude': partner.partner_longitude,
        }

    def _fetch_google_places_page(self, url, params, page_num):
        try:
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            _logger.exception('Fallo llamando a Google Places (página %s)', page_num)
            return None

    def _fetch_google_places_pages(self, search_url, params, api_key):
        """Pagina hasta GOOGLE_PLACES_MAX_PAGES sobre una búsqueda (Nearby o Text
        Search) ya armada, con reintentos en el next_page_token. Devuelve la lista
        cruda de 'results' de todas las páginas obtenidas."""
        raw_results = []
        page_params = params
        for page in range(GOOGLE_PLACES_MAX_PAGES):
            if page == 0:
                payload = self._fetch_google_places_page(search_url, page_params, page + 1)
            else:
                payload = None
                for attempt in range(GOOGLE_PLACES_NEXT_PAGE_MAX_RETRIES):
                    # Espera creciente (2s, 3s, 4s...): 2s fijos no bastan siempre --
                    # el next_page_token de Google no tiene un tiempo de activación fijo.
                    time.sleep(GOOGLE_PLACES_NEXT_PAGE_DELAY + attempt)
                    payload = self._fetch_google_places_page(search_url, page_params, page + 1)
                    if payload and payload.get('status') != 'INVALID_REQUEST':
                        break

            if not payload or payload.get('status') not in ('OK', 'ZERO_RESULTS'):
                if payload:
                    _logger.warning('Google Places devolvió status=%s (página %s)', payload.get('status'), page + 1)
                break

            raw_results += payload.get('results', [])
            next_page_token = payload.get('next_page_token')
            if not next_page_token:
                break
            page_params = {'pagetoken': next_page_token, 'key': api_key}
        return raw_results

    def _geocode_address(self, api_key):
        """Convierte la dirección completa (calle + CP + ciudad, los que estén
        rellenos) en lat/lng para poder buscar por radio real con Nearby Search --
        un Text Search de texto libre no respeta un código postal como filtro
        geográfico, solo lo trata como palabras más a buscar. Cuantos más campos
        estén rellenos, más preciso el punto geocodificado."""
        address = self._full_address_text()
        if not address:
            return None
        try:
            response = requests.get(
                GOOGLE_GEOCODE_URL, params={'address': address, 'key': api_key}, timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException:
            _logger.exception('Fallo geocodificando "%s"', address)
            return None
        if payload.get('status') != 'OK' or not payload.get('results'):
            _logger.warning('Geocoding sin resultados para "%s" (status=%s)', address, payload.get('status'))
            return None
        location = payload['results'][0]['geometry']['location']
        return location['lat'], location['lng']

    def _build_google_search_params(self, api_key, coords, google_type, type_label):
        if coords:
            lat, lng = coords
            search_url = GOOGLE_PLACES_NEARBYSEARCH_URL
            params = {
                'location': f'{lat},{lng}',
                'radius': GOOGLE_PLACES_SEARCH_RADIUS_METERS,
                'type': google_type,
                'key': api_key,
            }
            keyword = ' '.join(part for part in (self.restaurant_name, self.cuisine_type) if part)
            if keyword:
                params['keyword'] = keyword
        else:
            # Sin coordenadas (geocoding falló o no hay ciudad): se cae al texto libre
            # de antes, que al menos no deja al usuario sin resultados.
            search_url = GOOGLE_PLACES_TEXTSEARCH_URL
            query = f'{self.restaurant_name or type_label} {self.cuisine_type or ""} para grupos en {self._full_address_text()}'.replace('  ', ' ').strip()
            params = {'query': query, 'key': api_key}
        if self.max_price_level:
            # Nuestra escala (1=€ .. 4=€€€€) coincide 1:1 con el price_level de Google
            # (1=Inexpensive .. 4=Very Expensive) -- sin desplazamiento.
            params['maxprice'] = int(self.max_price_level)
        return search_url, params

    def _search_google(self, known_place_ids):
        api_key = self.env['ir.config_parameter'].sudo().get_param('restagrup.google_places_api_key')
        if not api_key:
            _logger.info('Google Places sin configurar (Ajustes > Restagrup) — solo se muestran partners.')
            return []

        known_place_ids = set(known_place_ids) | set(
            self.env['res.partner'].search([('restaurant_google_place_id', '!=', False)])
            .mapped('restaurant_google_place_id')
        )

        selected_types = [
            (google_type, type_label)
            for field_name, google_type, type_label in GOOGLE_PLACE_TYPE_FIELDS
            if getattr(self, field_name)
        ] or [('restaurant', 'restaurantes')]  # salvaguarda si se desmarcan los 4

        coords = self._geocode_address(api_key)

        # Un mismo local puede tener varios tipos en Google a la vez (un bar de tapas
        # puede salir tanto en la búsqueda 'bar' como en 'restaurant'), así que se
        # deduplica por place_id entre las distintas búsquedas por tipo.
        raw_results = []
        seen_place_ids = set()
        for google_type, type_label in selected_types:
            search_url, params = self._build_google_search_params(api_key, coords, google_type, type_label)
            for place in self._fetch_google_places_pages(search_url, params, api_key):
                place_id = place.get('place_id')
                if place_id and place_id in seen_place_ids:
                    continue
                if place_id:
                    seen_place_ids.add(place_id)
                raw_results.append(place)

        candidates = [
            place for place in raw_results
            if place.get('place_id') not in known_place_ids
        ]
        candidates.sort(
            key=lambda p: (p.get('rating') or 0, p.get('user_ratings_total') or 0),
            reverse=True,
        )

        lines = []
        for place in candidates:
            google_price = place.get('price_level')
            location = place.get('geometry', {}).get('location', {})
            lines.append({
                'search_id': self.id,
                'source': 'google',
                'name': place.get('name', ''),
                # Nearby Search devuelve 'vicinity' (dirección corta); Text Search
                # (el fallback) devuelve 'formatted_address'.
                'address': place.get('vicinity') or place.get('formatted_address', ''),
                'rating': place.get('rating') or 0,
                'review_count': place.get('user_ratings_total') or 0,
                'google_place_id': place.get('place_id'),
                # 1:1 con la escala de Google -- su nivel 0 ("Free") no tiene
                # equivalente en la nuestra (empieza en 1=€), se deja sin precio.
                'price_level': str(google_price) if google_price and 1 <= google_price <= 4 else False,
                # Ya viene en la misma respuesta de Places -- gratis, sin llamada
                # extra. Permite pintar el mapa propio sin depender de que el
                # resultado se haya guardado como contacto.
                'latitude': location.get('lat'),
                'longitude': location.get('lng'),
            })
        return lines


class RestaurantSearchLine(models.Model):
    _name = 'restagrup.restaurant.search.line'
    _inherit = ['mail.thread']
    _description = 'Resultado del buscador de restaurantes'
    _order = 'sequence, id'

    search_id = fields.Many2one('restagrup.restaurant.search', required=True, ondelete='cascade', index=True)
    lead_id = fields.Many2one(related='search_id.lead_id', store=True, string='Grupo')
    sequence = fields.Integer(default=10)
    default_sequence = fields.Integer(
        default=10,
        help='Copia del orden en que se encontró el resultado, para poder volver a "Por defecto"'
             ' después de reordenar por otro criterio.',
    )
    source = fields.Selection([('partner', 'Ya en Odoo'), ('google', 'Google Places')], required=True)
    name = fields.Char(string='Nombre')
    address = fields.Char(string='Dirección')
    quote_reply_date = fields.Datetime(
        string='Respuesta del restaurante', copy=False, readonly=True,
        help='Cuándo contestó el restaurante a la petición de presupuesto (reunión 12/11, 4.6: el aviso salta aunque'
             ' no dé un precio único).')
    phone = fields.Char(string='Teléfono')
    email = fields.Char(string='Email')
    rating = fields.Float(string='Rating')
    review_count = fields.Integer(string='Nº reseñas')
    google_place_id = fields.Char(string='Google Place ID')
    google_website = fields.Char(
        string='Web (Google)', copy=False,
        help='La web del restaurante según Google. Se pide junto al teléfono y pasa a la ficha al añadirlo como contacto.')
    menu_price_local = fields.Char(related='menu_id.price_summary', string='Precio del menú')
    menu_is_foreign = fields.Boolean(related='menu_id.is_foreign_currency')
    client_price_local = fields.Char(
        string='Agencia (su moneda)', compute='_compute_client_price_local',
        help='El precio por persona a la agencia en la moneda del restaurante (con el cambio guardado). Vacío si cobra en euros.')

    @api.depends('quote_client_price_per_person', 'known_price_pp', 'partner_id.restaurant_currency_code')
    def _compute_client_price_local(self):
        for line in self:
            price = line.quote_client_price_per_person or line.known_price_pp
            line.client_price_local = line.partner_id.restagrup_local_price_text(price) if line.partner_id else ''

    quote_price_local = fields.Char(
        string='Restaurante (su moneda)', compute='_compute_quote_price_local',
        help='El precio por persona del restaurante en su moneda, con el cambio guardado. Vacío si cobra en euros.')

    @api.depends('quote_price_pp', 'partner_id.restaurant_currency_code', 'menu_id.cost_price', 'menu_id.currency_id')
    def _compute_quote_price_local(self):
        exchange = self.env['restagrup.exchange']
        company_currency = self.env.company.currency_id
        for line in self:
            line.quote_price_local = ''
            if line.menu_id.is_foreign_currency and line.menu_id.cost_price:
                # Con menú, el precio exacto que apuntó el restaurante (sin pasar por los euros redondeados).
                line.quote_price_local = line.menu_id.cost_price_label
                continue
            currency = exchange.currency_by_code(line.partner_id.restaurant_currency_code or 'EUR')
            rate = exchange.eur_per_unit(currency) if currency and currency != company_currency else 0
            if line.quote_price_pp and rate:
                line.quote_price_local = '%s %s' % (_format_amount(round(line.quote_price_pp / rate, 2)), currency.name)
    google_details_date = fields.Datetime(
        string='Datos de Google pedidos el', copy=False,
        help='Cuándo se pidió a Google su ficha de contacto (de pago). Con fecha no se vuelve a pedir.')
    google_opening_hours = fields.Char(string='Horario (Google)', copy=False)
    google_url = fields.Char(string='Enlace de Google Maps', copy=False)
    google_zone = fields.Char(string='Barrio (Google)', copy=False)
    google_country_code = fields.Char(string='País (Google)', copy=False, size=2)
    google_business_status = fields.Char(string='Estado del negocio (Google)', copy=False)
    partner_id = fields.Many2one('res.partner', string='Contacto')

    cuisine_type = fields.Char(string='Tipo de cocina')
    price_level = fields.Selection(selection=PRICE_LEVEL_SELECTION, string='Nivel de precio')
    price_label = fields.Char(string='Precio', compute='_compute_price_label')
    capacity = fields.Integer(string='Aforo (grupos)')
    bus_parking = fields.Boolean(string='Parking de autobús')
    suitable_corporate = fields.Boolean(string='Apto corporativo')
    suitable_school = fields.Boolean(string='Apto escolar')
    suitable_family = fields.Boolean(string='Apto familiar')
    internal_notes = fields.Text(string='Notas internas')

    etiqueta = fields.Selection(selection=ETIQUETA_SELECTION, string='Etiqueta', default='visto', required=True)
    partner_restaurant_rating = fields.Selection(
        related='partner_id.restaurant_internal_rating', string='Valoración interna',
    )
    # Restagrup trabaja por precio de menú por persona, nunca por total del grupo: lo que se escribe es el
    # precio por persona y el total sale de multiplicarlo por los comensales de la búsqueda.
    quote_price_pp = fields.Float(
        string='Precio por persona (€)',
        help='Lo que cobra el restaurante por persona (nuestro coste). El total del grupo se calcula solo.',
    )
    quote_amount = fields.Float(
        string='Total del grupo (€)', digits=(16, 2),
        compute='_compute_quote_amount', inverse='_inverse_quote_amount', store=True, readonly=False,
        help='Precio por persona × comensales de la búsqueda.',
    )
    quote_notes = fields.Text(string='Notas del presupuesto')
    cancel_reason_id = fields.Many2one('restagrup.cancel.reason', string='Motivo de cancelación', copy=False)
    cancel_note = fields.Text(string='Nota de cancelación', copy=False)
    cancelled_date = fields.Datetime(string='Cancelado el', copy=False)
    quote_received_date = fields.Datetime(
        string='Presupuesto recibido el', copy=False,
        help='Cuándo llegó el presupuesto del restaurante: al extraerlo la IA de su respuesta, o al'
             ' registrarlo a mano si no se había fijado antes.',
    )
    quote_raw_text = fields.Text(
        string='Texto de la respuesta del restaurante',
        help='Pega aquí el email/mensaje del restaurante para que la IA proponga el'
             ' importe -- siempre a revisar antes de registrar, nunca se registra sola.',
    )
    quote_requested_date = fields.Datetime(string='Fecha de solicitud', copy=False)
    quote_reminder_sent_date = fields.Datetime(
        string='Recordatorio enviado', copy=False,
        help='Fecha del recordatorio automático. Solo se manda uno por petición: se'
             ' vacía al volver a pedir presupuesto.',
    )
    quote_days_pending = fields.Integer(
        string='Días esperando presupuesto', compute='_compute_quote_days_pending',
    )
    quote_is_stale = fields.Boolean(
        string='Petición colgada', compute='_compute_quote_days_pending',
        help='Lleva más de %s días en "Solicitado" sin presupuesto recibido ni descartado.' % QUOTE_STALE_DAYS,
    )
    quote_pending_confirmation = fields.Boolean(
        string='Importe sin confirmar', compute='_compute_quote_pending_confirmation',
        help='La IA propuso un importe a partir de la respuesta del restaurante, pero nadie lo ha'
             ' registrado todavía. Hasta confirmarlo, el restaurante no cuenta como "presupuesto recibido".',
    )
    quote_client_price = fields.Float(
        string='Precio al cliente (€)', compute='_compute_quote_client_price', digits=(16, 2),
        help='Presupuesto del restaurante + margen de Restagrup (solo uso interno: se calcula con el'
             ' margen de Ajustes → Restagrup en cada lectura).',
    )
    is_chosen = fields.Boolean(string='Elegido', compute='_compute_is_chosen')
    partner_incomplete = fields.Boolean(
        string='Ficha incompleta', compute='_compute_partner_data_sheet',
        help='El contacto vinculado tiene datos de grupo sin rellenar (A3).',
    )
    missing_fields_text = fields.Char(string='Datos que faltan', compute='_compute_partner_data_sheet')
    warnings_text = fields.Char(
        string='Avisos', compute='_compute_warnings_text',
        help='Choques conocidos con la petición: aforo menor que los comensales o día de cierre en el evento.',
    )
    google_maps_url = fields.Char(string='Enlace Maps', compute='_compute_google_maps_url')
    latitude = fields.Float(string='Latitud', digits=(16, 6))
    longitude = fields.Float(string='Longitud', digits=(16, 6))

    @api.depends('price_level')
    def _compute_price_label(self):
        labels = dict(PRICE_LEVEL_SELECTION)
        for line in self:
            line.price_label = labels.get(line.price_level, '')

    @api.depends('search_id.chosen_line_id')
    def _compute_is_chosen(self):
        for line in self:
            line.is_chosen = line.search_id.chosen_line_id.id == line.id

    def _quote_pax(self):
        """Comensales con los que se multiplica el precio por persona; sin comensales, el precio es el total."""
        self.ensure_one()
        return int(self.search_id.min_capacity or 0) or 1

    @api.depends('quote_price_pp', 'search_id.min_capacity')
    def _compute_quote_amount(self):
        for line in self:
            line.quote_amount = round(line.quote_price_pp * line._quote_pax(), 2) if line.quote_price_pp else 0.0

    def _inverse_quote_amount(self):
        """Compatibilidad con lo que aún da el total (respuestas con total, demos): se reparte por persona."""
        for line in self:
            line.quote_price_pp = line.quote_amount / line._quote_pax() if line.quote_amount else 0.0

    @api.depends('etiqueta', 'quote_amount')
    def _compute_quote_pending_confirmation(self):
        for line in self:
            line.quote_pending_confirmation = bool(line.quote_amount) and line.etiqueta == 'solicitado'

    @api.depends('quote_amount', 'partner_id.restaurant_margin_custom', 'partner_id.restaurant_margin_percent',
                 'partner_id.country_id')
    def _compute_quote_client_price(self):
        pricing = self.env['restagrup.pricing']
        for line in self:
            line.quote_client_price = (
                round(pricing.apply_margin(line.quote_amount, partner=line.partner_id), 2) if line.quote_amount else 0.0
            )

    @api.depends(
        'partner_id.is_restaurant', 'partner_id.restaurant_capacity', 'partner_id.restaurant_closed_weekday',
        'partner_id.restaurant_language', 'partner_id.restaurant_group_manager',
        'partner_id.restaurant_group_mobile',
    )
    def _compute_partner_data_sheet(self):
        for line in self:
            missing = line.partner_id._restaurant_missing_labels() if line.partner_id.is_restaurant else []
            line.partner_incomplete = bool(missing)
            line.missing_fields_text = ', '.join(missing)

    @api.depends(
        'capacity', 'partner_id.restaurant_closed_weekday',
        'search_id.min_capacity', 'search_id.event_id.event_date', 'search_id.lead_id.restagrup_service_date',
    )
    def _compute_warnings_text(self):
        for line in self:
            search = line.search_id
            warnings = []
            if line.capacity and search.min_capacity and line.capacity < search.min_capacity:
                warnings.append(_('Aforo %(cap)s < %(pax)s pax') % {'cap': line.capacity, 'pax': search.min_capacity})
            event_date = search.event_id.event_date or search.lead_id.restagrup_service_date
            closed = line.partner_id.restaurant_closed_weekday
            if event_date and closed in WEEKDAY_PLURALS and WEEKDAY_CODES[event_date.weekday()] == closed:
                warnings.append(_('Cierra los %(day)s (servicio en ese día)') % {'day': WEEKDAY_PLURALS[closed]})
            line.warnings_text = ' · '.join(warnings)

    @api.depends('etiqueta', 'quote_requested_date')
    def _compute_quote_days_pending(self):
        now = fields.Datetime.now()
        for line in self:
            if line.etiqueta == 'solicitado' and line.quote_requested_date:
                days = (now - line.quote_requested_date).days
            else:
                days = 0
            line.quote_days_pending = days
            line.quote_is_stale = line.etiqueta == 'solicitado' and days >= QUOTE_STALE_DAYS

    @api.depends('google_place_id', 'address', 'name')
    def _compute_google_maps_url(self):
        for line in self:
            if line.google_place_id:
                line.google_maps_url = f'https://www.google.com/maps/place/?q=place_id:{line.google_place_id}'
            elif line.address:
                line.google_maps_url = f'https://www.google.com/maps/search/?api=1&query={quote(line.address)}'
            else:
                line.google_maps_url = False

    def _fetch_google_phone(self):
        """Google Places Text Search (la búsqueda inicial) no devuelve teléfono -- solo
        lo da el endpoint Place Details, que es una llamada aparte y facturable por
        restaurante. Por coste, solo se pide aquí, bajo demanda, para el restaurante
        concreto que el usuario elige o añade como contacto -- nunca para los 20
        resultados de golpe."""
        self.ensure_one()
        if self.source != 'google' or not self.google_place_id or self.google_details_date:  # ya consultado
            return
        api_key = self.env['ir.config_parameter'].sudo().get_param('restagrup.google_places_api_key')
        if not api_key:
            return
        # Una sola consulta: teléfono y web (de contacto, ya de pago) y, sin coste extra, horario, enlace de Maps,
        # estado del negocio y componentes de la dirección (barrio y país). Ronda 01/12.
        params = {
            'place_id': self.google_place_id,
            'fields': ('formatted_phone_number,international_phone_number,website,opening_hours,url,'
                       'business_status,address_component'),
            'language': 'es',
            'key': api_key,
        }
        try:
            response = requests.get(GOOGLE_PLACES_DETAILS_URL, params=params, timeout=10)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException:
            _logger.exception('Fallo pidiendo teléfono a Google Places Details (place_id=%s)', self.google_place_id)
            return
        if payload.get('status') != 'OK':
            _logger.warning('Google Places Details devolvió status=%s para place_id=%s', payload.get('status'), self.google_place_id)
            return
        result = payload.get('result') or {}
        phone = result.get('formatted_phone_number') or result.get('international_phone_number')
        vals = {'google_details_date': fields.Datetime.now()}
        if phone and not self.phone:
            vals['phone'] = phone
        if result.get('website') and not self.google_website:
            vals['google_website'] = result['website']
        weekdays = (result.get('opening_hours') or {}).get('weekday_text') or []
        if weekdays:
            vals['google_opening_hours'] = '; '.join(weekdays)
        if result.get('url'):
            vals['google_url'] = result['url']
        if result.get('business_status'):
            vals['google_business_status'] = result['business_status']
        components = result.get('address_components') or []
        vals['google_zone'] = self._google_zone_from_components(components) or False
        vals['google_country_code'] = self._google_country_code_from_components(components) or False
        self.write(vals)

    @staticmethod
    def _google_zone_from_components(components):
        """El barrio de la dirección de Google (neighborhood, si no sublocality), o ''."""
        for kind in ('neighborhood', 'sublocality_level_1', 'sublocality'):
            for component in components:
                if kind in (component.get('types') or []) and component.get('long_name'):
                    return component['long_name']
        return ''

    @staticmethod
    def _google_country_code_from_components(components):
        for component in components:
            if 'country' in (component.get('types') or []):
                return (component.get('short_name') or '')[:2].upper()
        return ''

    def _partner_vals_from_google(self):
        """Datos que trae el resultado (Google Places o lo escrito a mano) para la ficha del contacto."""
        self.ensure_one()
        return {
            'street': self.address,
            'phone': self.phone,
            'email': self.email,
            'website': self.google_website,
            'restaurant_opening_hours': self.google_opening_hours,
            'restaurant_maps_url': self.google_url or self.google_maps_url,
            'restaurant_zone': self.google_zone,
            'restaurant_google_place_id': self.google_place_id,
            'restaurant_google_rating': self.rating,
            'restaurant_google_review_count': self.review_count,
            'restaurant_cuisine_type': self.cuisine_type,
            'restaurant_price_level': self.price_level,
            # Ya la teníamos (Google la da gratis en la búsqueda) -- evita que
            # base_geolocalize tenga que geocodificar de cero.
            'partner_latitude': self.latitude,
            'partner_longitude': self.longitude,
        }

    def action_add_as_partner(self):
        self.ensure_one()
        if self.partner_id:
            return
        self._fetch_google_phone()
        # Reunión 12/11 (3.5): la dirección de Google («calle, CP ciudad, España») se trocea antes de crear la
        # ficha; si no, con la ciudad de la búsqueda ya puesta, todo se quedaba en «Calle».
        Partner = self.env['res.partner']
        google_vals = self._partner_vals_from_google()
        # Reunión 01/12: el país (y su moneda) salen del final de la dirección de Google; sin esto una ficha de
        # Estambul se quedaba sin país y con euros.
        country = (self.google_country_code and self.env['res.country'].search(
            [('code', '=', self.google_country_code)], limit=1)) or Partner._restagrup_country_from_address(self.address)
        if country:
            google_vals = dict(
                google_vals, country_id=country.id,
                restaurant_currency_code=Partner._restagrup_currency_code_for_country(country))
        vals = Partner._restagrup_split_address_vals(google_vals)
        if vals is google_vals:
            vals = Partner._restagrup_split_city_vals(google_vals, self.search_id.city)
        existing = self.google_place_id and self.env['res.partner'].search(
            [('restaurant_google_place_id', '=', self.google_place_id)], limit=1,
        )
        if existing:
            # La ficha ya existe: Google solo rellena lo que esté vacío, nunca pisa lo que alguien escribió.
            fill = {name: value for name, value in vals.items() if value and not existing[name]}
            # La moneda ya viene con valor (EUR por defecto): solo se propone si la ficha no tenía país.
            fill.pop('restaurant_currency_code', None)
            if existing.country_id:
                fill.pop('country_id', None)
            elif country:
                fill['restaurant_currency_code'] = google_vals['restaurant_currency_code']
            # Reunión 12/11 (5.2): si se añade desde la búsqueda de restaurantes, es un restaurante aunque la
            # ficha ya existiera sin marcar (si no, sus menús no se pueden registrar).
            existing.write(dict(fill, is_restaurant=True))
            self._google_notes_on_partner(existing, fill)
            self.write({'partner_id': existing.id, 'source': 'partner'})
            return
        partner = self.env['res.partner'].create(dict(
            vals,
            name=self.name,
            is_restaurant=True,
            city=vals.get('city') or self.search_id.city,
            company_type='company',
            date_localization=fields.Date.context_today(self) if self.latitude else False,
        ))
        self._google_notes_on_partner(partner, vals)
        self.write({'partner_id': partner.id, 'source': 'partner'})

    def _google_notes_on_partner(self, partner, saved_vals):
        """Deja constancia en la ficha de lo que vino de Google y hay que revisar: el horario sale sin confirmar (la
        marca evita buscarlo después en su web) y un negocio cerrado para siempre se avisa."""
        self.ensure_one()
        if saved_vals.get('restaurant_opening_hours'):
            partner.write({'restaurant_hours_web_date': fields.Datetime.now()})
            partner.message_post(body=_(
                'Horario leído de Google, sin confirmar: %s. Corrígelo si no es correcto.',
                saved_vals['restaurant_opening_hours']))
        if self.google_business_status == 'CLOSED_PERMANENTLY':
            partner.message_post(body=_('Google indica que este negocio está cerrado permanentemente.'))
        elif self.google_business_status == 'CLOSED_TEMPORARILY':
            partner.message_post(body=_('Google indica que este negocio está cerrado temporalmente.'))

    def action_mark_visto(self):
        self.write({'etiqueta': 'visto'})

    def action_mark_interesado(self):
        """Solo antes de pedir presupuesto: un restaurante ya pedido o con presupuesto no vuelve atrás."""
        lines = self.filtered(lambda l: l.etiqueta not in QUOTE_DONE_ETIQUETAS)
        lines.write({'etiqueta': 'interesado'})
        for line in lines:
            line.search_id.message_post_if_exists(_('%s: marcado como interesado.') % line.name)

    def action_mark_descartado(self):
        """Descartar el elegido le quita la elección (antes seguía como elegido). El presupuesto se guarda: con
        «Recuperar» o «Elegir» vuelve sin pedirlo otra vez (ronda de ajustes 09/11)."""
        self.write({'etiqueta': 'descartado'})
        for line in self:
            if line.search_id.chosen_line_id == line:
                line.search_id.chosen_line_id = False
            line.search_id.message_post_if_exists(_('%s: descartado.') % line.name)

    def _has_kept_quote(self):
        """Tenía un presupuesto ya registrado (precio y fecha de recibido)."""
        self.ensure_one()
        return bool(self.quote_amount and self.quote_received_date)

    def action_recover_quote(self):
        """Un restaurante descartado que ya había dado presupuesto vuelve con sus mismas condiciones."""
        for line in self:
            if not line._has_kept_quote():
                raise UserError(_('%s no tenía presupuesto registrado: pídeselo.') % line.name)
            line.etiqueta = 'presupuesto_recibido'
            line.search_id.message_post_if_exists(_('%(name)s: recuperado con su presupuesto (%(price)s).') % {
                'name': line.name, 'price': line._quote_price_text()})

    def action_rate_liked(self):
        self._set_restaurant_rating('liked')

    def action_rate_neutral(self):
        self._set_restaurant_rating('neutral')

    def action_rate_disliked(self):
        self._set_restaurant_rating('disliked')

    def _set_restaurant_rating(self, rating):
        """La valoración es del restaurante (res.partner), no de esta línea de
        búsqueda -- por eso persiste entre búsquedas futuras del mismo sitio."""
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_(
                'Añade este resultado como contacto antes de valorarlo -- la'
                ' valoración se guarda en la ficha del restaurante.'
            ))
        self.partner_id.restaurant_internal_rating = rating

    def action_request_quote(self, subject=None, body_text=None, email_to=None):
        """Envía un email real pidiendo presupuesto, por el mecanismo de mail thread
        de Odoo (no un mail.mail suelto) -- así el mensaje queda enlazado a esta línea
        con un Message-Id real, y una respuesta del restaurante que la conserve en
        References/In-Reply-To se enlaza sola vía message_update(). Requiere email de
        contacto (solo lo tienen los resultados 'Ya en Odoo' o los Google ya
        convertidos a partner a mano, Google Places nunca devuelve email).

        Reunión 12/11 (4.1): desde la pantalla se pasa antes por la ventana «Revisar y enviar»
        (`action_open_quote_request`), que llama aquí con el asunto, el texto y los destinatarios ya revisados."""
        self.ensure_one()
        email_to = email_to or self._get_quote_email_to()
        search = self.search_id
        if subject is None or body_text is None:
            subject, body_text = self._quote_request_content()
        subject, body_text = self.env['restagrup.mail.template']._with_locator(
            subject, body_text, search.lead_id._restagrup_locator())
        body_html = Markup('<br/>').join(Markup.escape(line) for line in body_text.splitlines())

        self.message_post(
            body=body_html,
            subject=subject,
            message_type='email',
            subtype_xmlid='mail.mt_comment',
            email_from=search.user_id.email or self.env.user.email,
            email_add_signature=False,  # el texto ya lleva {firma}
            outgoing_email_to=email_to,
        )

        self.write({
            'etiqueta': 'solicitado',
            'quote_requested_date': fields.Datetime.now(),
            'quote_reminder_sent_date': False,
        })
        # Ronda 20/11 (1b): el Chatter del grupo lleva también lo que se escribió, no solo que se pidió.
        # Reunión 23/11: en el envío a varios, un solo mensaje al final (_restagrup_after_multi_send), no uno por restaurante.
        if not self.env.context.get('restagrup_bulk_send'):
            sent = Markup('<p>%s</p><p><b>%s</b></p><p>%s</p>') % (
                _('Presupuesto solicitado a %(name)s (%(email)s).') % {'name': self.name, 'email': email_to},
                subject, body_html) + self._restagrup_original_mail_html()
            search.message_post_if_exists(sent)

    def _quote_request_content(self, values=None):
        """(asunto, texto) de la petición de presupuesto con la plantilla, sin enviar."""
        self.ensure_one()
        values = values or self._mail_values(self.env.user.name)
        return self.env['restagrup.mail.template']._compose('quote_request', values, self._quote_request_fallback)

    def action_open_quote_request(self):
        """Reunión 12/11 (4.1/3.6/3.7): ventana para revisar el correo y elegir a quién va antes de enviarlo."""
        self.ensure_one()
        # Ronda 20/11 (1a): sin email la ventana se abre igual y se escribe en «Otros emails» (restaurantes de Google).
        subject, body_text = self._quote_request_content()
        return self.env['restagrup.send.wizard']._open_for(
            self, subject, body_text, partner=self.partner_id, title=_('Pedir presupuesto a %s') % self.name)

    def _restagrup_send_reviewed(self, subject, body_text, emails, attachments=None):
        """Lo que hace la ventana «Revisar y enviar» al pulsar Enviar."""
        self.ensure_one()
        if not (self.partner_id.email or self.email or '').strip() and emails:
            self.email = emails[0]  # ronda 20/11 (1a): el email escrito en la ventana queda en la tarjeta
        return self.action_request_quote(subject=subject, body_text=body_text, email_to=', '.join(emails))

    def _restagrup_default_send_emails(self):
        """Emails a los que va por defecto: los de la ficha y, si no tiene, el del contacto."""
        self.ensure_one()
        email = self._get_quote_email_to(required=False)
        return [email] if email else []

    def _restagrup_menu_for_mail(self):
        """Menú que rellena {menu}: el elegido en la ventana (contexto) o el de la tarjeta."""
        self.ensure_one()
        if 'restagrup_menu_override' in self.env.context:
            return self.env['restagrup.restaurant.menu'].browse(self.env.context['restagrup_menu_override'] or [])
        return self.menu_id

    def _mail_values(self, signer_name):
        """Marcadores de las plantillas de los correos a este restaurante."""
        self.ensure_one()
        search = self.search_id
        event = search.event_id
        when = ' '.join(part for part in (
            event.event_date.strftime('%d/%m/%Y') if event.event_date else '', (event.event_type_id.name or '').lower(),
        ) if part)
        pax = event.pax or search.min_capacity or '?'
        return {
            'grupo': ', '.join(part for part in (when, _('%s pax') % pax) if part),
            'restaurante': self.partner_id.name or self.name or '',
            'fecha': event.event_date.strftime('%d/%m/%Y') if event.event_date else '',
            'servicio': (event.event_type_id.name or '').lower(),
            'hora': _format_hour(event.event_time) if event.event_time else '',
            'ciudad': search.city or event.city or '',
            'pax': event.pax or search.min_capacity or '?',
            # Reunión 23/11: el desplegable de «Revisar y enviar» elige el menú sin tocar aún la tarjeta
            'menu': self._restagrup_menu_for_mail()._render_text_for_restaurant()
            if self._restagrup_menu_for_mail() else '',
            # Reunión 12/11 (8.3): también las notas del servicio para agencia y restaurante.
            'notas': '\n'.join(part for part in ((search.notes or '').strip(), (event.notes or '').strip()) if part),
            'empresa': self.env.company.name,
            'firma': signer_name,
            'localizador': search.lead_id._restagrup_locator() or '',
        }

    def _quote_request_fallback(self):
        """El texto de siempre, por si alguien borró la plantilla."""
        values = self._mail_values(self.env.user.name)
        return (_('Presupuesto para grupos — %(localizador)s — %(ciudad)s %(fecha)s') % values,
                _('Hola,\n\nSomos %(empresa)s y estamos organizando un evento en %(ciudad)s para %(pax)s personas.'
                  ' ¿Podríais enviarnos vuestro presupuesto?\n\nGracias,\n%(firma)s') % values)

    def _get_quote_email_to(self, required=True):
        self.ensure_one()
        email_to = (self.partner_id.email or self.email or self._quote_contact_email() or '').strip()
        if not email_to and required:
            raise UserError(_(
                'Este resultado no tiene email de contacto. Añádelo como contacto'
                ' (o edítalo en la ficha) antes de pedir presupuesto.'
            ))
        return email_to

    def _quote_contact_email(self):
        """Reunión 12/11 (3.6): el email puesto en un contacto del restaurante (Pedro) y no en la ficha."""
        self.ensure_one()
        return self._quote_contacts()[:1].email or ''

    def _quote_contacts(self):
        """Contactos del restaurante con email (los de la ficha de la compañía)."""
        self.ensure_one()
        return self.partner_id.child_ids.filtered(lambda partner: partner.active and (partner.email or '').strip())

    def _quote_reminder_content(self, signer_name):
        """Asunto y texto plano (con firma) del recordatorio de una petición sin respuesta."""
        self.ensure_one()
        values = self._mail_values(signer_name)

        def fallback():
            subject = _('Recordatorio: petición de presupuesto — %(ciudad)s, %(pax)s pax') % values
            text = QUOTE_REMINDER_DEFAULT_TEXT % {'company': self.env.company.name}
            return subject, '\n'.join(text.splitlines() + ['', signer_name])

        return self.env['restagrup.mail.template']._compose('quote_reminder', values, fallback)

    def _post_email(self, subject, body_text, email_to):
        """Correo real por el hilo de la línea (un mail.thread, no un mail.mail suelto): queda enlazado y una
        respuesta que conserve References se enlaza sola."""
        self.ensure_one()
        self.message_post(
            body=Markup('<br/>').join(Markup.escape(line) for line in body_text.splitlines()),
            subject=subject,
            message_type='email',
            subtype_xmlid='mail.mt_comment',
            email_from=self.env['restagrup.system.mail'].email_from(
                self.search_id.user_id.email or self.env.user.email),
            email_add_signature=False,  # el texto ya lleva {firma}
            outgoing_email_to=email_to,
        )

    def _post_quote_reminder(self, subject, body_text, email_to):
        """Envía el recordatorio por el hilo de la línea (mismo mecanismo que action_request_quote:
        message_post con outgoing_email_to) y lo anota. Solo se manda uno por petición."""
        self.ensure_one()
        search = self.search_id
        self._post_email(subject, body_text, email_to)
        self.write({'quote_reminder_sent_date': fields.Datetime.now()})
        search.message_post_if_exists(_(
            'Recordatorio enviado a %(name)s (%(email)s): lleva %(days)s días sin responder.'
        ) % {'name': self.name, 'email': email_to, 'days': self.quote_days_pending})

    def action_send_quote_reminder(self):
        """Recordatorio de una petición sin respuesta, enviado ya (sin cola de aprobación): lo usa el
        modo automático y quien lo dispara a mano. Texto propio y configurable -- no repite el cuerpo
        de la petición original."""
        self.ensure_one()
        email_to = self._get_quote_email_to()
        subject, body_text = self._quote_reminder_content(self.env.user.name)
        self._post_quote_reminder(subject, body_text, email_to)

    @api.model
    def _cron_send_quote_reminders(self):
        """Cron diario: un recordatorio por cada petición colgada que aún no lo tenga. Con el modo de
        envíos "con aprobación" (por defecto) lo deja en la cola Pendientes de aprobar; en modo
        automático lo envía. Una línea sin email no debe parar al resto."""
        threshold = fields.Datetime.now() - timedelta(days=QUOTE_STALE_DAYS)
        lines = self.search([
            ('etiqueta', '=', 'solicitado'),
            ('quote_requested_date', '<=', threshold),
            ('quote_reminder_sent_date', '=', False),
        ])
        queue = self.env['restagrup.pending.mail']
        automatic = queue._is_automatic('quote_reminder')
        for line in lines:
            try:
                with self.env.cr.savepoint():
                    if automatic and queue._is_automatic('quote_reminder', line.partner_id):
                        line.action_send_quote_reminder()
                    else:
                        queue._enqueue_quote_reminder(line)
            except UserError as exc:
                _logger.warning(
                    'Recordatorio de presupuesto omitido para la línea %s: %s', line.id, exc,
                )

    @api.model
    def message_new(self, msg_dict, custom_values=None):
        """Un correo al buzón de restaurantes que no contesta a ninguno de nuestros hilos no puede crear una línea
        (no sabemos de qué búsqueda es): va a «Correos por revisar» en vez de perderse con un error."""
        if (custom_values or {}).get('search_id'):
            return super().message_new(msg_dict, custom_values=custom_values)
        return self.env['restagrup.inbox.mail'].message_new(msg_dict, custom_values={
            'category': 'other',
            'summary': _('Correo de un restaurante que no contesta a ninguna petición ni hoja: '
                         'mira de qué grupo es.'),
        })

    def message_update(self, msg_dict, update_vals=None):
        res = super().message_update(msg_dict, update_vals=update_vals)
        for line in self:
            line._restagrup_log_reply(msg_dict)
            line._restagrup_classify_quote_response(msg_dict)
        return res

    def _restagrup_log_reply(self, msg_dict):
        """Toda respuesta de un restaurante queda reflejada en el chatter de la búsqueda
        con un extracto, se pueda clasificar o no (p. ej. una respuesta tardía de un
        restaurante ya descartado)."""
        self.ensure_one()
        raw_body = msg_dict.get('body') or ''
        text = html2plaintext(raw_body).strip() if raw_body else ''
        if not text:
            return
        excerpt = text if len(text) <= REPLY_EXCERPT_CHARS else text[:REPLY_EXCERPT_CHARS].rstrip() + '…'
        self.search_id.message_post_if_exists(_(
            '%(name)s ha respondido: «%(excerpt)s»'
        ) % {'name': self.name, 'excerpt': excerpt})

    def _restagrup_classify_quote_response(self, msg_dict):
        """Misma idea que purchase_order.py::_restagrup_classify_response (hoja de
        servicio) -- aquí para la respuesta a la petición de presupuesto de una línea
        de búsqueda. Nunca registra el presupuesto sola: solo extrae y dejan la
        revisión al usuario, igual que action_extract_quote_from_text."""
        self.ensure_one()
        if self.etiqueta != 'solicitado':
            return
        raw_body = msg_dict.get('body') or ''
        text = html2plaintext(raw_body).strip() if raw_body else ''
        if not text:
            return
        from .restaurant_menu_ai import _attachment_text  # noqa: PLC0415 -- orden de registro de modelos
        attached = _attachment_text(msg_dict.get('attachments'))
        if attached:
            text = '%s\n\n%s' % (text, attached)

        self.quote_reply_date = fields.Datetime.now()
        connector = self.env['restagrup.llm.connector']
        data, provider, _log = connector.run('quote_extraction', EXTRACT_QUOTE_SYSTEM_PROMPT, text, source=self, label=self.name)
        if not data:
            return
        data = self._restagrup_with_vat(data)

        vals = self._quote_price_vals(data)
        has_price = bool(vals)
        if has_price:
            vals['quote_received_date'] = fields.Datetime.now()
        notes = self._restagrup_quote_notes(data)
        if notes:
            vals['quote_notes'] = notes
        if vals:
            self.write(vals)
        self._restagrup_menus_from_reply(data.get('menus'))
        if has_price:
            note = _('%(name)s: respuesta de presupuesto recibida por email, precio extraído'
                     ' por IA (%(provider)s) — revisa antes de registrar.')
        else:
            # Varios menús con precios distintos: no hay un precio que revisar, lo elige una persona.
            note = _('%(name)s: respuesta de presupuesto recibida por email, sin un precio único (leída por IA,'
                     ' %(provider)s) — elige el menú o escribe el precio por persona a mano.')
        self.search_id.message_post_if_exists(note % {'name': self.name, 'provider': provider}
                                              + self._restagrup_vat_note(data))

    def action_extract_quote_from_text(self):
        """Propone importe y notas leyendo el texto pegado -- nunca registra sola,
        el usuario revisa el resultado y pulsa 'Registrar' aparte (mismo patrón que
        la extracción de leads en restagrup_email_ai)."""
        self.ensure_one()
        text = (self.quote_raw_text or '').strip()
        if not text:
            raise UserError(_('Pega primero el texto de la respuesta del restaurante.'))
        connector = self.env['restagrup.llm.connector']
        data, provider, _log = connector.run('quote_extraction', EXTRACT_QUOTE_SYSTEM_PROMPT, text, source=self, label=self.name)
        if data is None:
            raise UserError(_(
                'No se pudo extraer el importe automáticamente (IA no configurada o'
                ' sin respuesta) -- introduce el presupuesto a mano.'
            ))
        data = self._restagrup_with_vat(data)
        vals = self._quote_price_vals(data)
        if not vals:
            raise UserError(_(
                'La IA no encontró un precio claro en el texto -- revísalo e'
                ' introduce el precio por persona a mano.'
            ))
        vals['quote_received_date'] = fields.Datetime.now()
        notes = self._restagrup_quote_notes(data)
        if notes:
            vals['quote_notes'] = notes
        self.write(vals)
        self.search_id.message_post_if_exists(_(
            '%(name)s: precio extraído por IA (%(provider)s) — revisa antes de registrar.'
        ) % {'name': self.name, 'provider': provider} + self._restagrup_vat_note(data))
        menus = data.get('menus')
        # Reunión 23/11: si la ficha ya tiene un menú igual o casi igual, se pregunta ANTES de crear otro.
        if self._restagrup_menu_matches(menus):
            return self.env['restagrup.menu.duplicate.wizard']._open_for(self, menus)
        self._restagrup_menus_from_reply(menus)
        return self.action_open_quote_form()

    def _quote_price_text(self):
        """«19,00 €/pers. (570,00 € el grupo)» para el historial."""
        self.ensure_one()
        fmt = self.env['restagrup.pricing'].format_amount
        text = _('%(pp)s €/pers. (%(total)s € el grupo)') % {
            'pp': fmt(self.quote_price_pp), 'total': fmt(self.quote_amount)}
        if self.quote_price_local:
            text = _('%(text)s · %(local)s/pers.') % {'text': text, 'local': self.quote_price_local}
        return text

    @api.model
    def _restagrup_with_vat(self, data):
        """Copia de lo extraído con los precios ya con IVA: si el restaurante los dio sin IVA se les suma el 10 %
        (reunión 12/11, 4.5). Lo original no se toca (queda en la Actividad IA)."""
        if data.get('iva_incluido') is not False:
            return data
        factor = 1 + RESTAURANT_VAT_RATE

        def with_vat(value):
            amount = self._restagrup_safe_float(value)
            return round(amount * factor, 2) if amount else value

        menus = [dict(menu, precio_persona=with_vat(menu.get('precio_persona'))) if isinstance(menu, dict) else menu
                 for menu in (data.get('menus') or [])]
        return dict(data, precio_persona=with_vat(data.get('precio_persona')), importe=with_vat(data.get('importe')),
                    menus=menus, vat_added=True)

    @api.model
    def _restagrup_quote_notes(self, data):
        """Notas del restaurante (salen a la agencia en la propuesta). Lo del IVA va al historial, no aquí."""
        return data.get('notas') or ''

    @api.model
    def _restagrup_vat_note(self, data):
        """Hallazgo guía 13/11: «se ha sumado el IVA» es para el equipo, no para la agencia."""
        if not data.get('vat_added'):
            return ''
        return ' ' + _('Precios dados sin IVA: se ha sumado el %s %%.') % round(RESTAURANT_VAT_RATE * 100)

    def _quote_price_vals(self, data):
        """Precio que propone la IA, siempre por persona: el que da el restaurante; si solo da el total, el
        total (se reparte entre los comensales); si no, el de su único menú con precio. Vacío si no hay
        un precio claro (p. ej. varios menús con precios distintos: elige una persona)."""
        price_pp = self._restagrup_safe_float(data.get('precio_persona'))
        if price_pp:
            return {'quote_price_pp': price_pp}
        total = self._restagrup_safe_float(data.get('importe'))
        if total:
            return {'quote_amount': total}
        menu_prices = [self._restagrup_safe_float(menu.get('precio_persona'))
                       for menu in (data.get('menus') or []) if isinstance(menu, dict)]
        menu_prices = [price for price in menu_prices if price]
        if len(menu_prices) == 1:
            return {'quote_price_pp': menu_prices[0]}
        return {}

    @staticmethod
    def _restagrup_safe_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def action_view_conversation(self):
        """Abre la ficha completa (con chatter) para ver el historial de la petición
        de presupuesto y, si ya llegó, la respuesta enlazada sola por email -- el
        diálogo de "Registrar presupuesto" nunca muestra el chatter (Odoo lo oculta
        dentro de cualquier diálogo), así que hace falta esta vista aparte, a página
        completa, para poder verlo."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'restagrup.restaurant.search.line',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_quote_form(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Registrar menú de %s') % self.name,
            'res_model': 'restagrup.restaurant.search.line',
            'res_id': self.id,
            'view_mode': 'form',
            'view_id': self.env.ref('restagrup_restaurants.view_restaurant_search_line_quote_form').id,
            'target': 'new',
        }

    def action_register_quote(self):
        self.ensure_one()
        if not self.quote_amount:
            raise UserError(_('Indica el precio por persona del presupuesto antes de registrarlo.'))
        if not self.partner_id and self.env.context.get('restagrup_ask_contact'):
            # Reunión 01/12: desde el diálogo «Registrar menú» no se guarda sin ficha; se pregunta antes de crear
            # el contacto.
            wizard = self.env['restagrup.add.partner.confirm'].create({
                'line_id': self.id, 'then_register': True,
                'message': _('«%s» todavía no es contacto. ¿Crear el contacto y registrar su menú?') % self.name})
            return {
                'type': 'ir.actions.act_window', 'name': _('Crear el contacto y registrar el menú'),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
            }
        if self.partner_id and not self.menu_id:
            # Sin pasar por «Leer y guardar el menú»: el precio escrito a mano también queda como menú de la ficha.
            self.menu_id = self._restagrup_store_menu({'precio_persona': self._restagrup_price_in_menu_currency()})
        self._review_quote_extraction()
        self.write({
            'etiqueta': 'presupuesto_recibido',
            'quote_received_date': self.quote_received_date or fields.Datetime.now(),
        })
        self.search_id.message_post_if_exists(_(
            '%(name)s: presupuesto recibido — %(price)s.'
        ) % {'name': self.name, 'price': self._quote_price_text()})
        if self.env.context.get('choose_after_register'):
            self._choose_line()
        return {'type': 'ir.actions.act_window_close'}

    def _restagrup_price_in_menu_currency(self):
        """El precio escrito (en euros) en la moneda del restaurante para su menú: 25 € = 1.250 TRY. Euros o sin
        cambio conocido: el mismo número."""
        self.ensure_one()
        currency = self.env['restagrup.exchange'].currency_by_code(self.partner_id.restaurant_currency_code or 'EUR')
        if currency == self.env.company.currency_id:
            return self.quote_price_pp
        exchange = self.env['restagrup.exchange']
        rate = exchange.eur_per_unit(currency)
        if not rate:
            try:
                exchange.refresh_rates(currency)
            except UserError:
                return self.quote_price_pp
            rate = exchange.eur_per_unit(currency)
        return round(self.quote_price_pp / rate, 2) if rate else self.quote_price_pp

    def _review_quote_extraction(self):
        """El importe registrado cierra la propuesta de la IA: confirmada si coincide, corregida si no."""
        log = self.env['restagrup.ai.log']._pending('quote_extraction', self)
        if not log:
            return
        try:
            output = json.loads(log.output or '{}')
        except (TypeError, ValueError):
            output = {}
        proposal = self._quote_price_vals(output if isinstance(output, dict) else {})
        proposed_pp = proposal.get('quote_price_pp') or proposal.get('quote_amount', 0.0) / self._quote_pax()
        log._close('confirmed' if abs(proposed_pp - self.quote_price_pp) < 0.005 else 'corrected')

    def action_open_whatsapp(self):
        """Abre WhatsApp (wa.me) con el teléfono de la tarjeta (Conchita 24/11).

        Reutiliza la normalización y los avisos de cositt_quick_whatsapp sobre un contacto
        temporal en memoria, de modo que sirve también para resultados de Google sin ficha.
        """
        self.ensure_one()
        if not self.phone:
            raise UserError(_('Este restaurante no tiene teléfono.'))
        return self.env['res.partner'].new({'phone': self.phone}).action_open_whatsapp()

    def action_open_restaurant(self):
        """Abre la ficha del restaurante desde su fila (propuesta, resultados). Un resultado de Google sin ficha
        pide confirmación antes de crearla (ronda 01/12)."""
        self.ensure_one()
        if not self.partner_id:
            wizard = self.env['restagrup.add.partner.confirm'].create({
                'line_id': self.id,
                'message': _('«%s» todavía no está en Odoo. ¿Añadirlo como contacto y abrir su ficha?') % self.name})
            return {
                'type': 'ir.actions.act_window', 'name': _('Añadir y abrir la ficha'),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
            }
        return {
            'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'res_id': self.partner_id.id,
            'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current',
        }

    def action_toggle_chosen(self):
        self.ensure_one()
        if self.search_id.chosen_line_id.id == self.id:
            self.search_id.chosen_line_id = False
            self.search_id.message_post_if_exists(_('Ya no es el elegido: %s.') % self.name)
            return
        if self.etiqueta == 'descartado' and self._has_kept_quote():
            self.action_recover_quote()
        if self.quote_pending_confirmation:
            # El importe llegó por email y lo propuso la IA, pero nadie lo ha confirmado:
            # en vez de dar error, se abre el diálogo de registro y, al confirmarlo, se elige.
            return self._action_open_register_and_choose()
        if self.etiqueta != 'presupuesto_recibido':
            raise UserError(_(
                'Solo se puede elegir un restaurante con presupuesto recibido.'
                ' Pide presupuesto y regístralo antes de elegirlo.'
            ))
        self._choose_line()

    def _action_open_register_and_choose(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Registrar menú y elegir'),
            'res_model': 'restagrup.restaurant.search.line',
            'res_id': self.id,
            'view_mode': 'form',
            'view_id': self.env.ref('restagrup_restaurants.view_restaurant_search_line_quote_form').id,
            'target': 'new',
            'context': {'choose_after_register': True},
        }

    def _choose_line(self):
        self.ensure_one()
        self._fetch_google_phone()
        self.search_id.chosen_line_id = self.id
        self.search_id.message_post_if_exists(_('Elegido: %(name)s (presupuesto %(price)s).') % {
            'name': self.name, 'price': self._quote_price_text(),
        })

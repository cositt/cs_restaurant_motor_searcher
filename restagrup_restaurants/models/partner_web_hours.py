# -*- coding: utf-8 -*-
"""Horario del restaurante gratis, leído de su web con la IA que ya usamos (ticket de Conchita 30/11, punto 4).

Se lee la portada (y, si hace falta, un par de páginas de horario o contacto del mismo dominio), se quita el código
y se le pide a la IA solo el horario. Solo rellena un horario vacío y deja constancia en la ficha de que sale de la
web y no está confirmado: la campaña de datos o una persona lo corrigen.
"""
import logging
import re
import time
from urllib.parse import urljoin, urlparse

import requests

from odoo import _, api, fields, models
from odoo.tools import html2plaintext

from .web_email import HEADERS, TIMEOUT, _host

_logger = logging.getLogger(__name__)

HOURS_HREF_RE = re.compile(r'href=["\']([^"\'#]*(?:horari|hours|contact|ubica|donde|llegar|reserva)[^"\'#]*)["\']',
                           re.IGNORECASE)
XML_DECLARATION_RE = re.compile(r'^\s*<\?xml[^>]*\?>', re.IGNORECASE)
SCRIPT_STYLE_RE = re.compile(r'<(script|style|noscript)\b.*?</\1>', re.IGNORECASE | re.DOTALL)
MAX_HTML_CHARS = 1_000_000
MAX_EXTRA_PAGES = 2
MAX_TEXT_CHARS = 8000
MAX_HOURS_CHARS = 200
HAS_TIME_RE = re.compile(r'\d')  # un horario real lleva al menos una cifra («13:30», «13-16», «24h»)
MANUAL_BATCH_LIMIT = 50
CRON_BATCH_LIMIT = 20
MAX_FAILED_ATTEMPTS = 2
PAUSE_SECONDS = 2  # entre fichas: la IA gratuita limita las peticiones (429)
MAX_FAILURE_STREAK = 3  # la IA falla tres veces seguidas (límite 429, caída): se para la ronda

HOURS_SYSTEM_PROMPT = """\
Eres un asistente que lee el texto de la web de un restaurante. Devuelve SOLO un objeto JSON con la clave "horario":
un texto corto con el horario de apertura de comida y cena y los días de cierre (p. ej. "L-S 13:00-16:00 y
20:00-23:30; domingo cerrado"), o null si el texto no lo dice claramente. Nunca inventes un horario."""


class ResPartnerWebHours(models.Model):
    _inherit = 'res.partner'

    @staticmethod
    def _restagrup_page_text(url):
        """El texto visible de una página, sin scripts ni estilos; '' si no se puede leer."""
        try:
            response = requests.get(url, timeout=TIMEOUT, headers=HEADERS)
            response.raise_for_status()
        except requests.RequestException:
            _logger.info('No se pudo leer %s buscando el horario', url)
            return None, ''
        html = XML_DECLARATION_RE.sub('', (response.text or '')[:MAX_HTML_CHARS])  # lxml rechaza el <?xml encoding?>
        return html, html2plaintext(SCRIPT_STYLE_RE.sub(' ', html)).strip()

    def _restagrup_hours_web_failed(self):
        """Cuenta un fallo transitorio; al llegar al máximo se marca como mirado y se descarta."""
        self.ensure_one()
        attempts = self.restaurant_hours_web_attempts + 1
        vals = {'restaurant_hours_web_attempts': attempts}
        if attempts >= MAX_FAILED_ATTEMPTS:
            vals['restaurant_hours_web_date'] = fields.Datetime.now()
        self.write(vals)

    def _restagrup_complete_hours_from_web(self, stats=None):
        """Rellena el horario vacío desde la web del restaurante. Devuelve True si se rellenó.
        `stats` (dict opcional) recoge si se llamó a la IA y si falló, para que la ronda sepa si la IA va mal."""
        stats = {} if stats is None else stats
        self.ensure_one()
        website = (self.website or '').strip()
        if self.restaurant_opening_hours or not website or urlparse(website).scheme not in ('http', 'https'):
            return False
        mark = {'restaurant_hours_web_date': fields.Datetime.now()}
        html, text = self._restagrup_page_text(website)
        if html is None:
            self._restagrup_hours_web_failed()  # web caída: un reintento al final de la ronda y se descarta
            return False
        host = _host(website)
        extra = []
        for href in HOURS_HREF_RE.findall(html):
            url = urljoin(website, href)
            if _host(url) == host and url != website and url not in extra and urlparse(url).scheme in ('http', 'https'):
                extra.append(url)
        hours = self._restagrup_hours_from_jsonld(html)  # primero los datos estructurados de la web: sin IA
        if not hours:
            pages = [text] + [self._restagrup_page_text(url)[1] for url in extra[:MAX_EXTRA_PAGES]]
            content = '\n\n'.join(page for page in pages if page)[:MAX_TEXT_CHARS]
            if not content:
                self.write(mark)
                return False
            data, _provider = self.env['restagrup.llm.connector'].extract_json(HOURS_SYSTEM_PROMPT, content)
            stats['ai_called'] = True
            if data is None:
                stats['ai_failed'] = True
                self._restagrup_hours_web_failed()  # la IA no respondió: un reintento al final de la ronda
                return False
            hours = str((data or {}).get('horario') or '').strip()[:MAX_HOURS_CHARS]
        if hours and not HAS_TIME_RE.search(hours):
            hours = ''  # días sin horas («Tu, We, Th -»): un horario a medias es peor que ninguno
        if hours:
            mark['restaurant_opening_hours'] = hours
        self.write(mark)
        if hours:
            self.message_post(body=_(
                'Horario leído de su web (%(web)s), sin confirmar: %(hours)s. Corrígelo si no es correcto.',
                web=website, hours=hours))
        return bool(hours)

    @api.model
    def _restagrup_hours_web_batch(self, limit=CRON_BATCH_LIMIT, pause=0):
        """Lee el horario de la web de los restaurantes que la tienen, sin horario y aún no mirados (primero los nuevos,
        luego los que fallaron una vez). Hace una pausa entre fichas y para la ronda tras varios fallos seguidos."""
        pending = self.search([
            ('is_restaurant', '=', True), ('restaurant_opening_hours', 'in', (False, '')),
            ('restaurant_hours_web_date', '=', False), ('website', '!=', False),
        ], limit=limit, order='restaurant_hours_web_attempts, id')  # los reintentos, al final de la ronda
        streak = 0
        for index, partner in enumerate(pending):
            if index and pause:
                time.sleep(pause)
            stats = {}
            try:
                with self.env.cr.savepoint():
                    partner._restagrup_complete_hours_from_web(stats)
            except Exception:  # una web rara no debe tumbar la ronda entera
                _logger.exception('Horario desde la web: fallo inesperado en la ficha %s', partner.id)
                partner._restagrup_hours_web_failed()
            if stats.get('ai_failed'):
                streak += 1  # solo cuenta la IA: una web muerta no dice nada de ella
            elif stats.get('ai_called'):
                streak = 0
            if streak >= MAX_FAILURE_STREAK:
                _logger.warning('Horario desde la web: la IA falla %s veces seguidas, se para la ronda', streak)
                break
        return len(pending)

    @api.model
    def _cron_complete_hours_web(self):
        self._restagrup_guess_websites_batch(CRON_BATCH_LIMIT)
        self._restagrup_hours_web_batch(CRON_BATCH_LIMIT, pause=PAUSE_SECONDS)

    def action_complete_hours_web(self):
        """Acción de la lista de contactos: lee el horario de la web de los restaurantes marcados (hasta 50)."""
        restaurants = self.filtered('is_restaurant')[:MANUAL_BATCH_LIMIT]
        for partner in restaurants:
            partner._restagrup_guess_website()  # si no tiene web, la deduce de su correo
        found = sum(1 for partner in restaurants if partner._restagrup_complete_hours_from_web())
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'success' if found else 'info', 'title': _('Horario desde la web'),
                'message': _('%(found)s horarios leídos de %(total)s restaurantes. Salen sin confirmar: revísalos.',
                             found=found, total=len(restaurants)),
            },
        }

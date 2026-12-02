# -*- coding: utf-8 -*-
"""La web del restaurante deducida de su correo y el horario leído de los datos estructurados de la web (reunión 02/12).

Solo el 3 % de los restaurantes tenía la web guardada, pero 2.500 tienen un correo con dominio propio (`@elamigo.es`),
que casi siempre es su web. Se comprueba que el dominio responde y se guarda dejando constancia en la ficha. El
horario se lee, sin IA, del JSON-LD de schema.org (`openingHours`, `openingHoursSpecification`) que muchas webs ya
publican; la IA queda para las que no lo tienen."""
import json
import logging
import re

import requests

from odoo import _, api, fields, models
from odoo.tools import email_normalize

from .web_email import HEADERS, TIMEOUT

_logger = logging.getLogger(__name__)

# Proveedores de correo (primera etiqueta del dominio: gmail.com, hotmail.es, yahoo.it…) y cadenas, cuyo dominio no es
# la web de un restaurante concreto.
MAIL_PROVIDERS = frozenset({
    'gmail', 'googlemail', 'hotmail', 'outlook', 'live', 'msn', 'yahoo', 'ymail', 'icloud', 'me', 'mac', 'aol', 'gmx',
    'protonmail', 'proton', 'mail', 'telefonica', 'movistar', 'terra', 'orange', 'wanadoo', 'free', 'sfr', 'laposte',
    'libero', 'virgilio', 'tiscali', 'alice', 'web', 't-online', 'arrakis', 'ono', 'vodafone', 'jazztel', 'yandex',
})
CHAINS = frozenset({
    'aramark', 'areas', 'hardrock', 'mcdonalds', 'burgerking', 'starbucks', 'telepizza', 'dominos', 'vips', 'fosters',
    'foodbox', 'goiko', 'lizarran', 'cerveceria100montaditos', 'tgifridays', 'kfc', 'subway', 'pansandcompany',
})
JSONLD_RE = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.IGNORECASE | re.DOTALL)
DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
DAY_LETTERS = ('L', 'M', 'X', 'J', 'V', 'S', 'D')
GUESS_TRIED = -1  # en `restaurant_hours_web_attempts`: la web ya se intentó deducir del correo (no se repite)
MAX_HOURS_CHARS = 200


def _day_index(value):
    name = str(value or '').rsplit('/', 1)[-1].strip().capitalize()
    return DAYS.index(name) if name in DAYS else None


def _day_runs(indexes):
    """[0, 1, 2, 5] -> 'L-X, S'"""
    runs, start, prev = [], None, None
    for index in sorted(set(indexes)) + [None]:
        if start is None:
            start = prev = index
        elif index is not None and index == prev + 1:
            prev = index
        else:
            runs.append(DAY_LETTERS[start] if start == prev else '%s-%s' % (DAY_LETTERS[start], DAY_LETTERS[prev]))
            start = prev = index
    return ', '.join(runs)


def _walk(node):
    """Todos los diccionarios de un JSON-LD, también los de `@graph` y los anidados."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _hours_of(node):
    text = node.get('openingHours')
    if isinstance(text, str) and text.strip():
        return text.strip()
    if isinstance(text, list) and any(isinstance(item, str) and item.strip() for item in text):
        return ', '.join(item.strip() for item in text if isinstance(item, str) and item.strip())
    specs = node.get('openingHoursSpecification')
    if isinstance(specs, dict):
        specs = [specs]
    groups = {}
    for spec in specs if isinstance(specs, list) else ():
        if not isinstance(spec, dict) or not spec.get('opens') or not spec.get('closes'):
            continue
        days = spec.get('dayOfWeek')
        indexes = [_day_index(day) for day in (days if isinstance(days, list) else [days])]
        slot = '%s-%s' % (str(spec['opens'])[:5], str(spec['closes'])[:5])
        if str(spec['opens'])[:5] == str(spec['closes'])[:5]:
            continue  # «00:00-00:00» es como muchas webs marcan un día cerrado
        groups.setdefault(slot, []).extend(i for i in indexes if i is not None)
    return '; '.join('%s %s' % (_day_runs(days), slot) for slot, days in groups.items() if days)


SEVEN_DAYS_RE = re.compile(r'Mo-Su|L-D|Mo,Tu,We,Th,Fr,Sa,Su|Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday')
DEFAULT_SLOT = '09:00-17:00'  # valor por defecto de varios plugins de WordPress
MACHINE_CLOSING = '23:59'


def _is_template_hours(hours):
    """Horarios que no son de verdad: los siete días de 09:00 a 17:00 (plantilla del plugin) o con cierre a las 23:59."""
    return MACHINE_CLOSING in hours or (DEFAULT_SLOT in hours and bool(SEVEN_DAYS_RE.search(hours)))


class ResPartnerWebGuess(models.Model):
    _inherit = 'res.partner'

    @staticmethod
    def _restagrup_hours_from_jsonld(html):
        """Horario de los datos estructurados de la página ('' si no los hay o no se pueden leer)."""
        for block in JSONLD_RE.findall(html or ''):
            try:
                data = json.loads(block.strip())
            except ValueError:
                continue
            for node in _walk(data):
                hours = _hours_of(node)
                if hours and not _is_template_hours(hours):
                    return hours[:MAX_HOURS_CHARS]
        return ''

    @staticmethod
    def _restagrup_website_candidates(email):
        """URLs a probar para la web de un restaurante según el dominio de su correo; [] si el dominio es de un proveedor
        de correo o de una cadena."""
        address = email_normalize(email or '') or ''
        domain = address.partition('@')[2]
        label = domain.split('.')[0]
        if not domain or label in MAIL_PROVIDERS or label in CHAINS:
            return []
        return ['https://%s' % domain] + ([] if domain.startswith('www.') else ['https://www.%s' % domain])

    def _restagrup_guess_website(self):
        """Guarda la web deducida del dominio del correo si responde. Devuelve la URL o False. Una web ya guardada no se
        toca. Si no responde no se vuelve a intentar (`GUESS_TRIED`)."""
        self.ensure_one()
        if (self.website or '').strip():
            return False
        for url in self._restagrup_website_candidates(self.email):
            try:
                response = requests.get(url, timeout=TIMEOUT, headers=HEADERS)
                response.raise_for_status()
            except requests.RequestException:
                continue
            self.write({'website': url})
            self.message_post(body=_('Web deducida del correo (%(email)s): %(url)s. Sin confirmar.',
                                     email=self.email, url=url))
            return url
        self.write({'restaurant_hours_web_attempts': GUESS_TRIED})
        return False

    @api.model
    def _restagrup_guess_websites_batch(self, limit=15):
        """Deduce la web de los restaurantes sin web guardada y con un correo de dominio propio, aún no intentados."""
        pending = self.search([
            ('is_restaurant', '=', True), ('website', 'in', (False, '')), ('email', '!=', False),
            ('restaurant_hours_web_attempts', '=', 0), ('restaurant_hours_web_date', '=', False),
        ])
        done = 0
        for partner in pending:
            if not partner._restagrup_website_candidates(partner.email):
                continue
            partner._restagrup_guess_website()
            done += 1
            if done >= limit:
                break
        return done

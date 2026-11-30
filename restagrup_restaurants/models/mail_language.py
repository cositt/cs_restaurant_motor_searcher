# -*- coding: utf-8 -*-
"""Conchita 30/11 (8): idioma de los correos a restaurantes y agencias.

- ``suggest(partner)``: idioma al que traducir según el país del contacto (o de su compañía). Regla de Conchita: idioma
  local para Portugal, Francia, Italia y Turquía; inglés para el resto de países de fuera (Alemania, Dinamarca,
  Reino Unido...); sin sugerencia para España, Andorra y los países de habla hispana, y si no hay país.
- ``translate(subject, body, code)``: traduce con la IA que ya usa Restagrup (Groq/Gemini, planes gratuitos)."""
import json

from odoo import models

TRANSLATE_LANGUAGES = [
    ('en', 'Inglés'),
    ('pt', 'Portugués'),
    ('fr', 'Francés'),
    ('it', 'Italiano'),
    ('de', 'Alemán'),
    ('tr', 'Turco'),
    ('da', 'Danés'),
]

LOCAL_LANGUAGE_BY_COUNTRY = {'PT': 'pt', 'FR': 'fr', 'IT': 'it', 'TR': 'tr'}
DEFAULT_FOREIGN_LANGUAGE = 'en'
SPANISH_SPEAKING_COUNTRIES = frozenset({
    'ES', 'AD', 'MX', 'AR', 'CO', 'CL', 'PE', 'VE', 'EC', 'UY', 'PY', 'BO', 'CR', 'PA', 'GT', 'HN', 'SV', 'NI', 'DO',
    'CU', 'PR', 'GQ'})

TRANSLATE_PROMPT = """Eres traductor de una agencia de grupos de restauración. Traduce al %(language)s el asunto y el
mensaje de un correo que la agencia manda a un restaurante o a otra agencia. Mantén el tono profesional y cercano.
Reglas estrictas:
- No cambies cifras, fechas, horas, importes, nombres propios, correos ni direcciones.
- Deja EXACTAMENTE igual los marcadores entre llaves, como {restaurante} o {menu}, y los saltos de línea.
- No añadas explicaciones ni comentarios.
Responde SOLO un JSON con las claves exactas "asunto" y "mensaje"."""


class RestagrupMailLanguage(models.AbstractModel):
    _name = 'restagrup.mail.language'
    _description = 'Idioma y traducción de los correos'

    def suggest(self, partner):
        """Código del idioma al que traducir los correos a este contacto, o False si basta el español."""
        partner = partner.exists()[:1] if partner else partner
        if not partner:
            return False
        country = partner.country_id or partner.commercial_partner_id.country_id
        code = country.code
        if not code or code in SPANISH_SPEAKING_COUNTRIES:
            return False
        return LOCAL_LANGUAGE_BY_COUNTRY.get(code, DEFAULT_FOREIGN_LANGUAGE)

    def translate(self, subject, body, code):
        """(asunto, texto) traducidos al idioma `code`, o None si la IA no contesta algo válido. Nunca lanza."""
        language = dict(TRANSLATE_LANGUAGES).get(code)
        if not language:
            return None
        result, _provider = self.env['restagrup.llm.connector'].extract_json(
            TRANSLATE_PROMPT % {'language': language.lower()},
            json.dumps({'asunto': subject, 'mensaje': body}, ensure_ascii=False))
        if not isinstance(result, dict):
            return None
        translated_subject, translated_body = result.get('asunto'), result.get('mensaje')
        if not (isinstance(translated_subject, str) and isinstance(translated_body, str)
                and translated_subject.strip() and translated_body.strip()):
            return None
        return translated_subject.strip(), translated_body.strip()

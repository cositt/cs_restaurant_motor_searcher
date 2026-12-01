# -*- coding: utf-8 -*-
"""Reunión 01/12: «Es agencia». Marca las agencias que ya había (empresas que no son restaurantes ni nuestra
compañía, la regla que usaba el menú Agencias)."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    count = env['res.partner']._restagrup_mark_existing_agencies()
    _logger.info('Es agencia: %s agencias existentes marcadas', count)

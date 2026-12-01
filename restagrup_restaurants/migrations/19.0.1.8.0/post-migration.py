# -*- coding: utf-8 -*-
"""Reunión 01/12: los menús que ya estaban en otra moneda y sin convertir (caso Galata) se pasan a euros con el último
cambio guardado (o el del BCE si no hay)."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    menus = env['restagrup.restaurant.menu'].with_context(active_test=False).search([])
    pending = menus.filtered(lambda m: m.is_foreign_currency and m.cost_price and not m.exchange_rate)
    pending._restagrup_auto_convert()
    _logger.info('Menús en otra moneda convertidos a euros: %s de %s', len(pending.filtered('exchange_rate')),
                 len(pending))

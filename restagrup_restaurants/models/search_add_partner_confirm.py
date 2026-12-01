# -*- coding: utf-8 -*-
"""Ronda de ajustes 01/12: el nombre de una tarjeta de Google lleva a la ficha del restaurante, pero esa ficha aún no
existe. Antes de crearla se pide confirmación: crearla consulta el teléfono a Google (de pago) y un clic en el nombre
se da con facilidad."""
from odoo import _, fields, models


class AddPartnerConfirm(models.TransientModel):
    _name = 'restagrup.add.partner.confirm'
    _description = 'Confirmar la creación de la ficha de un restaurante de Google'

    line_id = fields.Many2one('restagrup.restaurant.search.line', required=True, ondelete='cascade')
    message = fields.Char(readonly=True)

    def action_confirm(self):
        """Crea la ficha (o enlaza la que ya existía con ese lugar de Google) y la abre."""
        self.ensure_one()
        self.line_id.action_add_as_partner()
        return self.line_id.action_open_restaurant()

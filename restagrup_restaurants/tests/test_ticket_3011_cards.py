# -*- coding: utf-8 -*-
"""Conchita 30/11: tarjeta más limpia. Sin la etiqueta «Visto» (es solo el punto de partida) y con el teléfono
como texto: para llamar se usa el teléfono, para escribir el botón verde de WhatsApp."""
from lxml import etree

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTicket3011Cards(TransactionCase):

    def _card_arch(self):
        arch = self.env['restagrup.restaurant.search'].get_view(view_type='form')['arch']
        return etree.fromstring(arch.encode())

    def test_card_does_not_show_the_visto_badge(self):
        root = self._card_arch()
        badges = root.xpath('//span[contains(@t-attf-class, "badge-etiqueta")]')
        self.assertTrue(badges, 'la tarjeta sigue mostrando la etiqueta de los estados descartado/cancelado')
        for badge in badges:
            condition = (badge.get('t-elif') or '') + (badge.get('t-if') or '')
            self.assertIn("'visto'", condition, 'la etiqueta no debe salir con el estado «Visto»')

    def test_visto_remains_the_starting_state(self):
        lead = self.env['crm.lead'].create({'name': 'Grupo Visto'})
        search = self.env['restagrup.restaurant.search'].create({'lead_id': lead.id, 'city': 'Madrid', 'min_capacity': 5})
        line = self.env['restagrup.restaurant.search.line'].create({'search_id': search.id, 'source': 'google', 'name': 'X'})
        self.assertEqual(line.etiqueta, 'visto')

    def test_phone_is_plain_text_not_a_call_link(self):
        root = self._card_arch()
        self.assertFalse(root.xpath('//a[contains(@t-attf-href, "tel:")]'),
                         'el teléfono no debe ser un enlace de llamada: se confundía con el botón de WhatsApp')
        phones = root.xpath('//*[contains(@class, "o_restagrup_rest_phone")]')
        self.assertTrue(phones, 'el teléfono sigue visible como texto')
        self.assertIn('phone', phones[0].get('t-if') or '')

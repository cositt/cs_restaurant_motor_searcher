# -*- coding: utf-8 -*-
"""Ticket de Conchita 30/11 (tarde, puntos 6 y 7): «Pagos a restaurantes» con una sola columna de referencia (la del
expediente, como en agencias) y enlazada a su ficha."""
from lxml import etree

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRestaurantPaymentsList(TransactionCase):

    def _fields(self):
        view = self.env.ref('restagrup_agency_proposal.view_purchase_order_restaurant_payments_list')
        arch = self.env['purchase.order'].get_view(view.id)['arch']
        return [n.get('name') for n in etree.fromstring(arch).xpath('//list/field')], arch

    def test_single_reference_column_is_the_file(self):
        names, _arch = self._fields()
        self.assertIn('restagrup_sale_order_id', names)
        self.assertNotIn('name', names, 'sin la referencia P000xx duplicada')

    def test_reference_column_is_labelled_and_clickable(self):
        _names, arch = self._fields()
        node = etree.fromstring(arch).xpath("//field[@name='restagrup_sale_order_id']")[0]
        self.assertEqual(node.get('string'), 'Referencia')
        self.assertNotEqual(node.get('options') or '', "{'no_open': True}")
        self.assertFalse(node.get('widget') == 'char')

    def test_search_still_finds_by_purchase_order_name(self):
        arch = self.env['purchase.order'].get_view(
            self.env.ref('restagrup_agency_proposal.view_purchase_order_restaurant_payments_search').id,
            view_type='search')['arch']
        self.assertIn('name="name"', arch)

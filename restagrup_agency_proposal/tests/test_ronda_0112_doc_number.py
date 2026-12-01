# -*- coding: utf-8 -*-
"""Reunión 01/12: el nº de documento del grupo cambia con la fase (PET → PRE → EXP → TER), pero los PDF seguían
poniendo el del presupuesto (PET…). Ahora llevan el número de la fase en la que está el grupo."""
import re

from odoo.tests.common import TransactionCase, tagged

CONFIRMATION = 'restagrup_agency_proposal.report_booking_confirmation'
RESTAURANT = 'restagrup_agency_proposal.report_restaurant_confirmation'
VOUCHER = 'restagrup_agency_proposal.report_booking_voucher'


def _document_number(html):
    text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html.decode()))
    return re.search(r'DOCUMENTO Nº\s*(\S+)', text).group(1)


@tagged('post_install', '-at_install')
class TestDocumentNumberFollowsStage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        client = cls.env['res.partner'].create({'name': 'Agencia Número', 'email': 'a@example.com'})
        restaurant = cls.env['res.partner'].create({'name': 'Rest Número', 'is_restaurant': True})
        product = cls.env['product.template'].create({
            'name': 'Menú Número', 'type': 'service', 'standard_price': 20.0, 'sale_ok': True,
            'restaurant_id': restaurant.id}).product_variant_id
        cls.lead = cls.env['crm.lead'].create({'name': 'Grupo Número', 'partner_id': client.id})
        cls.order = cls.env['sale.order'].create({
            'partner_id': client.id, 'opportunity_id': cls.lead.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 20,
                                   'service_date': '2026-12-20', 'service_hour': 13.0})]})

    def _html(self, report, records):
        return self.env['ir.actions.report']._render_qweb_html(report, records.ids)[0]

    def test_order_keeps_its_petition_name(self):
        self.assertTrue(self.order.name.startswith('PET'))

    def test_document_number_takes_the_stage_prefix(self):
        self.lead._restagrup_move_to('expediente')
        number = self.order.restagrup_document_number()
        self.assertTrue(number.startswith('EXP'), number)
        self.assertEqual(number, self.lead.restagrup_doc_number)

    def test_second_quote_of_the_group_keeps_its_suffix(self):
        self.lead._restagrup_move_to('expediente')
        second = self.env['sale.order'].create({'partner_id': self.order.partner_id.id, 'opportunity_id': self.lead.id})
        self.assertTrue(second.name.endswith('-2'))
        self.assertEqual(second.restagrup_document_number(), self.lead.restagrup_doc_number + '-2')

    def test_without_group_the_order_name_stays(self):
        plain = self.env['sale.order'].create({'partner_id': self.order.partner_id.id})
        self.assertEqual(plain.restagrup_document_number(), plain.name)

    def test_pdfs_show_the_stage_number(self):
        self.lead._restagrup_move_to('expediente')
        self.order.action_confirm()
        purchase = self.order.restaurant_po_ids[:1]
        for report, records in ((CONFIRMATION, self.order), (VOUCHER, self.order), (RESTAURANT, purchase)):
            number = _document_number(self._html(report, records))
            self.assertTrue(number.startswith('EXP'), '%s: %s' % (report, number))

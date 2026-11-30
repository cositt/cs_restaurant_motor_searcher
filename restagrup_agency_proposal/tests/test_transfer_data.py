# -*- coding: utf-8 -*-
"""Ticket de Conchita 30/11 (tarde, punto 8): los datos para las transferencias a restaurantes salen solos de
«Pagos a restaurantes», con el formato del Word que Ángela prepara a mano cada día."""
from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged

IBAN_ES = 'ES91 2100 0418 4502 0005 1332'


@tagged('post_install', '-at_install')
class TestTransferData(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agency = cls.env['res.partner'].create({'name': 'Agencia Transferencias', 'email': 'tr@example.com'})
        cls.lunch = cls.env.ref('restagrup_core.event_type_lunch')
        cls.dinner = cls.env.ref('restagrup_core.event_type_dinner')
        cls.avila = cls._restaurant('Tres Siglos', 'Ávila', IBAN_ES)
        cls.no_bank = cls._restaurant('Sin Cuenta', 'Madrid', None)

    @classmethod
    def _restaurant(cls, name, city, iban):
        partner = cls.env['res.partner'].create({
            'name': name, 'is_restaurant': True, 'is_company': True, 'city': city, 'email': '%s@example.com' % name.replace(' ', '')})
        if iban:
            cls.env['res.partner.bank'].create({'partner_id': partner.id, 'acc_number': iban})
        return partner

    def _sheet(self, restaurant, cost=20.0, qty=30, event_type=None, days=5):
        product = self.env['product.template'].create({
            'name': 'Menú %s' % restaurant.name, 'type': 'service', 'standard_price': cost, 'list_price': cost + 5,
            'sale_ok': True, 'restaurant_id': restaurant.id}).product_variant_id
        lead = self.env['crm.lead'].create({'name': 'Grupo %s' % restaurant.name, 'partner_id': self.agency.id})
        order = self.env['sale.order'].create({
            'partner_id': self.agency.id, 'opportunity_id': lead.id,
            'order_line': [(0, 0, {
                'product_id': product.id, 'product_uom_qty': qty, 'service_hour': 14.0,
                'service_event_type_id': (event_type or self.lunch).id,
                'service_date': fields.Date.context_today(lead) + timedelta(days=days)})]})
        order.action_confirm()
        return order.restaurant_po_ids

    def test_block_follows_the_word_format(self):
        sheet = self._sheet(self.avila, cost=20.0, qty=30)
        lines = sheet._restagrup_transfer_block().split('\n')
        self.assertEqual(lines[0], 'Transferencia:')
        self.assertEqual(lines[1], 'Rest. Tres Siglos')
        self.assertEqual(lines[2], 'Comida Ávila %s' % sheet.restagrup_sale_order_id.name)
        self.assertEqual(lines[3], 'Importe: %s €' % self.env['purchase.order']._restagrup_format_transfer_amount(
            sheet.restagrup_amount_to_pay))
        self.assertEqual(lines[4], 'ES9121000418450200051332')

    def test_dinner_uses_its_service_type(self):
        sheet = self._sheet(self.avila, event_type=self.dinner)
        self.assertIn('Cena Ávila', sheet._restagrup_transfer_block())

    def test_amount_format_like_the_word(self):
        fmt = self.env['purchase.order']._restagrup_format_transfer_amount
        self.assertEqual(fmt(648.0), '648')
        self.assertEqual(fmt(979.2), '979.20')
        self.assertEqual(fmt(688.5), '688.50')

    def test_missing_iban_is_flagged_not_silent(self):
        sheet = self._sheet(self.no_bank)
        block = sheet._restagrup_transfer_block()
        self.assertIn('FALTA LA CUENTA', block)

    def test_wizard_joins_blocks_and_lists_missing_accounts(self):
        ok = self._sheet(self.avila)
        missing = self._sheet(self.no_bank)
        wizard = self.env['restagrup.transfer.data.wizard'].create({'purchase_order_ids': [(6, 0, (ok | missing).ids)]})
        self.assertIn('Rest. Tres Siglos', wizard.text)
        self.assertIn('Rest. Sin Cuenta', wizard.text)
        self.assertEqual(wizard.text.count('Transferencia:'), 2)
        self.assertIn('Sin Cuenta', wizard.missing_bank)
        self.assertNotIn('Tres Siglos', wizard.missing_bank)

    def test_already_paid_sheets_are_left_out(self):
        paid = self._sheet(self.avila)
        paid.restagrup_restaurant_paid = True
        wizard = self.env['restagrup.transfer.data.wizard'].create({'purchase_order_ids': [(6, 0, paid.ids)]})
        self.assertNotIn('Transferencia:', wizard.text or '')

    def test_list_button_opens_the_wizard(self):
        sheet = self._sheet(self.avila)
        action = sheet.action_restagrup_transfer_data()
        self.assertEqual(action['res_model'], 'restagrup.transfer.data.wizard')
        self.assertEqual(action['target'], 'new')
        wizard = self.env['restagrup.transfer.data.wizard'].browse(action['res_id'])
        self.assertIn('Rest. Tres Siglos', wizard.text)

    def test_docx_download_contains_the_blocks(self):
        import io, zipfile
        sheet = self._sheet(self.avila)
        wizard = self.env['restagrup.transfer.data.wizard'].create({'purchase_order_ids': [(6, 0, sheet.ids)]})
        action = wizard.action_download_docx()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        attachment = self.env['ir.attachment'].search([('res_model', '=', wizard._name), ('res_id', '=', wizard.id)])
        self.assertEqual(len(attachment), 1)
        import base64
        xml = zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas))).read('word/document.xml').decode()
        self.assertIn('Tres Siglos', xml)
        self.assertIn('Transferencia:', xml)

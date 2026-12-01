# -*- coding: utf-8 -*-
"""Reunión 01/12: la antelación del pago (48 h) se puede cambiar por restaurante (72 h, una semana…); sin dato,
manda la general de Ajustes. Los avisos de pago y la confirmación usan la del restaurante."""
from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.restagrup_agency_proposal.models.payment_dates import restaurant_payment_due_date


@tagged('post_install', '-at_install')
class TestRestaurantPaymentHours(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env['ir.config_parameter'].sudo()
        params.set_param('restagrup.send_mode', 'approval')
        params.search([('key', '=', 'restagrup.restaurant_payment_hours')]).unlink()
        cls.agency = cls.env['res.partner'].create({'name': 'Agencia horas', 'email': 'h@example.com'})
        cls.restaurant = cls.env['res.partner'].create({
            'name': 'Casa horas', 'is_restaurant': True, 'email': 'casa-h@example.com'})
        cls.env['res.partner.bank'].create({'partner_id': cls.restaurant.id, 'acc_number': 'ES7921000813610123456789'})

    def _sheet(self, days=20):
        product = self.env['product.template'].create({
            'name': 'Menú horas', 'type': 'service', 'standard_price': 20.0, 'list_price': 25.0,
            'sale_ok': True, 'restaurant_id': self.restaurant.id}).product_variant_id
        lead = self.env['crm.lead'].create({'name': 'Grupo horas', 'partner_id': self.agency.id})
        order = self.env['sale.order'].create({
            'partner_id': self.agency.id, 'opportunity_id': lead.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 30, 'service_hour': 14.0,
                                   'service_date': fields.Date.context_today(lead) + timedelta(days=days)})]})
        order.action_confirm()
        return order.restaurant_po_ids

    def test_default_is_the_general_setting(self):
        self.assertEqual(self.restaurant.restagrup_payment_hours, 0)
        self.assertEqual(self.restaurant.restagrup_effective_payment_hours(), 48)

    def test_restaurant_can_ask_for_a_week(self):
        self.restaurant.restagrup_payment_hours = 168
        self.assertEqual(self.restaurant.restagrup_effective_payment_hours(), 168)

    def test_due_date_uses_the_restaurant_hours(self):
        sheet = self._sheet()
        standard = restaurant_payment_due_date(sheet.restagrup_service_date, 48)
        self.assertEqual(sheet.restagrup_payment_due_date, standard)
        self.restaurant.restagrup_payment_hours = 168
        sheet.invalidate_recordset()
        self.assertEqual(sheet.restagrup_payment_due_date,
                         restaurant_payment_due_date(sheet.restagrup_service_date, 168))
        self.assertLess(sheet.restagrup_payment_due_date, standard)

    def test_confirmation_text_uses_the_restaurant_hours(self):
        sheet = self._sheet()
        self.restaurant.restagrup_payment_hours = 168
        self.assertIn('168 h', sheet.restagrup_restaurant_bank_text())

    def test_negative_hours_are_refused(self):
        from odoo.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.restaurant.restagrup_payment_hours = -5

    def test_field_is_on_the_restaurant_form(self):
        arch = self.env['res.partner'].get_view(self.env.ref('base.view_partner_form').id, 'form')['arch']
        self.assertIn('name="restagrup_payment_hours"', arch)

# -*- coding: utf-8 -*-
"""Ticket de Conchita 30/11 (tarde, punto 2): el «Contacto» de la petición solo ofrece agencias (y sus personas
de contacto), nunca restaurantes ni los contactos de un restaurante."""
from lxml import etree

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLeadContactOnlyAgencies(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env['res.partner']
        cls.agency = Partner.create({'name': 'Agencia Solo Contacto', 'is_company': True, 'is_agency': True})
        cls.agency_person = Partner.create({'name': 'Persona Agencia', 'parent_id': cls.agency.id})
        cls.restaurant = Partner.create({'name': 'Restaurante Solo Contacto', 'is_company': True, 'is_restaurant': True})
        cls.restaurant_person = Partner.create({'name': 'Persona Restaurante', 'parent_id': cls.restaurant.id})

    def _domain(self, model, xml_id):
        arch = self.env[model].get_view(self.env.ref(xml_id).id)['arch']
        node = etree.fromstring(arch).xpath("//field[@name='partner_id']")[0]
        return node.get('domain')

    def test_lead_form_partner_domain_excludes_restaurants(self):
        domain = self._domain('crm.lead', 'crm.crm_lead_view_form')
        self.assertTrue(domain, 'el contacto de la petición necesita dominio')
        from odoo.tools.safe_eval import safe_eval
        found = self.env['res.partner'].search(safe_eval(domain))
        self.assertIn(self.agency, found)
        self.assertIn(self.agency_person, found)
        self.assertNotIn(self.restaurant, found)
        self.assertNotIn(self.restaurant_person, found)

    def test_sale_order_form_partner_domain_excludes_restaurants(self):
        domain = self._domain('sale.order', 'sale.view_order_form')
        from odoo.tools.safe_eval import safe_eval
        found = self.env['res.partner'].search(safe_eval(domain))
        self.assertIn(self.agency, found)
        self.assertNotIn(self.restaurant, found)
        self.assertNotIn(self.restaurant_person, found)

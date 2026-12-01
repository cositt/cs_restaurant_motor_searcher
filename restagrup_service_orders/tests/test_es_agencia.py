# -*- coding: utf-8 -*-
"""Reunión 01/12: «Es agencia», como «Es restaurante». Las agencias dejan de ser «toda empresa que no es
restaurante»: el menú Agencias y el contacto del presupuesto usan la casilla."""
from lxml import etree

from odoo.tests.common import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestIsAgency(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env['res.partner']
        cls.agency = Partner.create({'name': 'Agencia Casilla', 'is_company': True, 'is_agency': True})
        cls.person = Partner.create({'name': 'Persona Casilla', 'parent_id': cls.agency.id})
        cls.cousin = Partner.create({'name': 'Primo Suelto', 'is_company': True})
        cls.restaurant = Partner.create({'name': 'Rest Casilla', 'is_company': True, 'is_restaurant': True})

    def test_flag_defaults_to_false(self):
        self.assertFalse(self.cousin.is_agency)

    def test_agencies_menu_uses_the_flag(self):
        action = self.env['res.partner'].restagrup_action_agencies()
        found = self.env['res.partner'].search(action['domain'])
        self.assertIn(self.agency, found)
        self.assertNotIn(self.cousin, found)
        self.assertNotIn(self.restaurant, found)
        self.assertTrue(action['context'].get('default_is_agency'))

    def _contact_domain(self, model, xml_id):
        arch = self.env[model].get_view(self.env.ref(xml_id).id)['arch']
        return safe_eval(etree.fromstring(arch).xpath("//field[@name='partner_id']")[0].get('domain'))

    def test_quote_contact_only_agencies_and_their_people(self):
        for model, xml_id in (('crm.lead', 'crm.crm_lead_view_form'), ('sale.order', 'sale.view_order_form')):
            found = self.env['res.partner'].search(self._contact_domain(model, xml_id))
            self.assertIn(self.agency, found, model)
            self.assertIn(self.person, found, model)
            self.assertNotIn(self.cousin, found, model)
            self.assertNotIn(self.restaurant, found, model)

    def test_flag_is_on_the_partner_form_and_agency_form(self):
        for xml_id in ('base.view_partner_form', 'restagrup_service_orders.view_partner_agency_form'):
            arch = self.env['res.partner'].get_view(self.env.ref(xml_id).id, 'form')['arch']
            self.assertIn('name="is_agency"', arch, xml_id)

    def test_restaurant_cannot_be_agency(self):
        self.env['res.partner'].browse(self.restaurant.id).write({'is_agency': True})
        self.assertFalse(self.restaurant.is_agency)
        self.cousin.write({'is_agency': True, 'is_restaurant': True})
        self.assertFalse(self.cousin.is_agency)

    def test_migration_marks_existing_companies_not_restaurants_nor_own(self):
        self.agency.is_agency = False
        self.env['res.partner']._restagrup_mark_existing_agencies()
        self.assertTrue(self.agency.is_agency)
        self.assertTrue(self.cousin.is_agency)  # la regla vieja: empresa que no es restaurante
        self.assertFalse(self.restaurant.is_agency)
        self.assertFalse(self.env.company.partner_id.is_agency)
        self.assertFalse(self.person.is_agency)  # personas de contacto no

    def test_contacts_search_has_both_filters(self):
        arch = self.env['res.partner'].get_view(self.env.ref('base.view_res_partner_filter').id, 'search')['arch']
        self.assertIn('name="restagrup_is_agency"', arch)
        self.assertIn('name="restagrup_is_restaurant"', arch)

    def test_stage_indicator_has_a_blue_border_on_the_lead_form(self):
        arch = self.env['crm.lead'].get_view(self.env.ref('crm.crm_lead_view_form').id, 'form')['arch']
        block = arch.split('o_restagrup_stage_indicator', 1)[1].split('</div>', 1)[0]
        self.assertIn('border-primary', block)
        self.assertIn('name="stage_id"', block)

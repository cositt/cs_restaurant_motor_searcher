# -*- coding: utf-8 -*-
"""Ronda de ajustes 01/12 (puntos 2 y 3): el correo de la propuesta saluda por el nombre y las opciones de la
propuesta se pueden ocultar (la agencia descarta una y pide más) sin perder el histórico."""
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from .test_lead_proposal import ProposalSetup


@tagged('post_install', '-at_install')
class TestRonda0112(ProposalSetup, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_group()

    def _wizard(self, lead=None):
        lead = lead or self.lead
        action = lead.action_open_proposal_wizard()
        return self.env[action['res_model']].with_context(action.get('context', {})).create({'lead_id': lead.id})

    # --- 2. «Hola {nombre},» ---

    def test_greeting_uses_the_contact_name(self):
        self.assertTrue(self._wizard().body.startswith('Hola Erika Zarandona,'))

    def test_greeting_without_name_stays_plain(self):
        lead = self.env['crm.lead'].create({'name': 'Grupo sin contacto'})
        self.assertTrue(self._wizard(lead).body.startswith('Hola,\n'))

    def test_body_is_signed_by_the_assigned_salesperson(self):
        user = self.env['res.users'].create({'name': 'Marta Comercial', 'login': 'marta.comercial@example.test'})
        self.lead.user_id = user
        body = self._wizard().body
        self.assertTrue(body.startswith('Hola Erika Zarandona,'))
        self.assertTrue(body.rstrip().endswith('Un saludo,\nMarta Comercial'))

    def test_signature_falls_back_to_the_company_without_salesperson(self):
        self.lead.user_id = False
        body = self._wizard().body
        self.assertTrue(body.rstrip().endswith('Un saludo,\n%s' % self.env.company.name))

    # --- 3. ocultar opciones de la propuesta ---

    def _names(self, search):
        return [row['line'].name for row in search.restagrup_comparison_rows()]

    def test_hidden_option_leaves_the_proposal_rows(self):
        self.fria.action_hide_from_proposal()
        self.assertTrue(self.fria.proposal_hidden)
        self.assertEqual(self._names(self.malaga), ['Bodega El Pimpi'])
        self.assertNotIn('Restaurante La Fría', self._wizard()._fw_review_proposal())

    def test_hidden_option_stays_in_the_tab_and_in_history(self):
        self.fria.action_hide_from_proposal()
        self.assertIn(self.fria, self.lead.restagrup_proposal_line_ids)
        self.assertEqual(self.fria.etiqueta, 'presupuesto_recibido')
        self.assertIn('La Fría', ' '.join(self.malaga.message_ids.mapped('body')))

    def test_agency_cannot_pick_a_hidden_option_from_the_link(self):
        self.fria.action_hide_from_proposal()
        self.assertFalse(self.lead._restagrup_portal_choose(self.malaga.id, self.fria.id))
        self.assertFalse(self.malaga.chosen_line_id)

    def test_cannot_hide_the_chosen_option(self):
        self.fria.action_toggle_chosen()
        with self.assertRaisesRegex(UserError, 'elegido'):
            self.fria.action_hide_from_proposal()

    def test_show_again_restores_it(self):
        self.fria.action_hide_from_proposal()
        self.fria.action_show_in_proposal()
        self.assertFalse(self.fria.proposal_hidden)
        self.assertEqual(len(self.malaga.restagrup_comparison_rows()), 2)

    def test_service_with_everything_hidden_stops_the_send(self):
        self.telmo.action_hide_from_proposal()
        with self.assertRaisesRegex(UserError, 'Sevilla'):
            self._wizard().action_send()

    def test_proposal_not_ready_when_all_options_are_hidden(self):
        for line in (self.fria, self.pimpi, self.telmo):
            line.action_hide_from_proposal()
        self.assertFalse(self.lead.restagrup_proposal_ready)

    def test_hiding_is_not_copied(self):
        self.fria.action_hide_from_proposal()
        self.assertFalse(self.fria.copy().proposal_hidden)

    def test_screen_has_the_hide_buttons(self):
        arch = self.env['crm.lead'].get_view(view_type='form')['arch']
        for text in ('name="action_hide_from_proposal"', 'name="action_show_in_proposal"', 'name="proposal_hidden"'):
            self.assertIn(text, arch)

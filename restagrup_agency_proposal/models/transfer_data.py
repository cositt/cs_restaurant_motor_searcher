# -*- coding: utf-8 -*-
"""Datos para las transferencias a restaurantes (ticket de Conchita 30/11, punto 8).

Ángela prepara cada día un Word con cuatro datos por restaurante (nombre, «servicio ciudad expediente», importe y
cuenta) para dar las órdenes de pago en el banco. Aquí salen solos de «Pagos a restaurantes», con el mismo formato.
"""
import base64
import io
import zipfile
from xml.sax.saxutils import escape

from odoo import _, api, fields, models

MISSING_BANK = 'FALTA LA CUENTA BANCARIA (pídesela al restaurante)'

_DOCX_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
_DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>')


def build_docx(lines):
    """Un .docx mínimo (un párrafo por línea) sin depender de ninguna librería externa."""
    paragraphs = ''.join(
        '<w:p><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % escape(line) for line in lines)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body>'
        '</w:document>' % paragraphs)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', _DOCX_CONTENT_TYPES)
        archive.writestr('_rels/.rels', _DOCX_RELS)
        archive.writestr('word/document.xml', document)
    return buffer.getvalue()


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    @api.model
    def _restagrup_format_transfer_amount(self, amount):
        """«648» si es redondo, «979.20» si no: como lo escribe Ángela en su Word."""
        return '%d' % amount if round(amount, 2) == int(amount) else '%.2f' % amount

    def _restagrup_transfer_service_name(self):
        self.ensure_one()
        types = self.order_line.mapped('restagrup_sale_line_id.service_event_type_id')
        return types[:1].name or _('Comida')

    def _restagrup_transfer_block(self):
        """Las cinco líneas de una transferencia, listas para copiar."""
        self.ensure_one()
        restaurant = self.partner_id.commercial_partner_id
        currency = self.currency_id
        symbol = '€' if not currency or currency.name == 'EUR' else currency.name
        iban = self._restagrup_restaurant_iban() or MISSING_BANK
        return '\n'.join([
            _('Transferencia:'),
            'Rest. %s' % restaurant.name,
            ' '.join(part for part in (
                self._restagrup_transfer_service_name(), restaurant.city, self.restagrup_sale_order_id.name) if part),
            _('Importe: %(amount)s %(symbol)s', amount=self._restagrup_format_transfer_amount(
                self.restagrup_amount_to_pay), symbol=symbol),
            iban,
        ])

    def action_restagrup_transfer_data(self):
        """Botón de «Pagos a restaurantes»: los datos de las hojas marcadas, para las órdenes de pago."""
        wizard = self.env['restagrup.transfer.data.wizard'].create({'purchase_order_ids': [(6, 0, self.ids)]})
        return {
            'type': 'ir.actions.act_window', 'res_model': wizard._name, 'res_id': wizard.id,
            'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new', 'name': _('Datos de transferencia'),
        }


class TransferDataWizard(models.TransientModel):
    _name = 'restagrup.transfer.data.wizard'
    _description = 'Datos para las transferencias a restaurantes'

    purchase_order_ids = fields.Many2many('purchase.order', string='Hojas de servicio')
    text = fields.Text(string='Datos', compute='_compute_text')
    missing_bank = fields.Text(string='Sin cuenta', compute='_compute_text')

    def _payable_sheets(self):
        return self.purchase_order_ids.filtered(lambda sheet: not sheet.restagrup_restaurant_paid).sorted(
            lambda sheet: (sheet.restagrup_service_date or fields.Date.today(), sheet.id))

    @api.depends('purchase_order_ids', 'purchase_order_ids.restagrup_restaurant_paid',
                 'purchase_order_ids.restagrup_amount_to_pay')
    def _compute_text(self):
        for wizard in self:
            sheets = wizard._payable_sheets()
            wizard.text = '\n\n'.join(sheet._restagrup_transfer_block() for sheet in sheets)
            wizard.missing_bank = '\n'.join(
                sheet.partner_id.commercial_partner_id.name for sheet in sheets if not sheet._restagrup_restaurant_iban())

    def action_download_docx(self):
        self.ensure_one()
        lines = (self.text or '').split('\n')
        attachment = self.env['ir.attachment'].create({
            'name': 'Datos transferencia %s.docx' % fields.Date.context_today(self),
            'datas': base64.b64encode(build_docx(lines)),
            'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        })
        return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=true' % attachment.id, 'target': 'self'}

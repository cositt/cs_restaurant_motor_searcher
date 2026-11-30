# -*- coding: utf-8 -*-
{
    'name': 'Restagrup - Propuesta a agencias',
    'version': '19.0.1.3.0',
    'category': 'Custom',
    'summary': 'PDF de propuesta de restaurantes para la agencia, con link de portal',
    'description': '''
        Wizard para elegir una búsqueda de restaurantes y generar una propuesta en
        PDF (informe QWeb) enviable a la agencia, con un link de portal para que la
        vean sin necesidad de cuenta interna.
    ''',
    'author': 'Cositt Technology',
    'depends': ['sale_management', 'portal', 'restagrup_service_orders'],
    'data': [
        'security/ir.model.access.csv',
        'reports/restaurant_proposal_report.xml',
        'reports/client_comparison_report.xml',
        'reports/booking_documents.xml',
        'reports/invoice_report.xml',
        'views/payment_views.xml',  # antes: actualiza la vista que usaba los textos de pago ya quitados
        'views/sale_order_views.xml',
        'views/purchase_order_views.xml',
        'views/client_comparison_wizard_views.xml',
        'views/portal_templates.xml',
        'views/lead_proposal_views.xml',
        'views/chosen_menu_wizard_views.xml',
        'views/print_wizard_views.xml',
        'views/restaurant_search_views.xml',
        'views/close_checklist_views.xml',
        'data/conversation_subtype_data.xml',
        'data/firewall_close_data.xml',
        'data/firewall_dishes_data.xml',
        'data/agency_payment_data.xml',
        'data/restaurant_payment_data.xml',
        'data/restaurant_invoice_data.xml',
        'views/restaurant_payment_views.xml',
        'views/transfer_data_views.xml',
        'data/saved_filters_data.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'restagrup_agency_proposal/static/src/js/conversation_refresh.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}

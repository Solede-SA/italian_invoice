"""Chi non ha permessi sui documenti viene rifiutato prima che il metodo legga o scriva qualcosa."""

import frappe
from frappe.tests import IntegrationTestCase

from italian_invoice.api.company.bank import get_default_bank_account
from italian_invoice.api.delivery_note_billing_adjustment import calculate_billing_gap
from italian_invoice.api.sales_invoice import recalculate_payment_schedule
from italian_invoice.utilities.fatture import (
	get_invoice_lines_from_json,
	get_invoice_number_from_json,
	get_supplier_vat_from_json,
)
from italian_invoice.utilities.fatture_passive import (
	create_purchase_invoice_from_document,
	create_supplier_item,
	find_matching_items,
	get_items_by_supplier,
	get_open_purchase_documents_summary,
)

# Il permesso sul singolo documento lo legge: per questi serve una riga che esiste davvero
DOCUMENTI = ("Delivery Note", "Sales Invoice")
OSTILI = (
	(get_default_bank_account, {"company": "_Test"}),
	(calculate_billing_gap, {"delivery_note_name": "_Test"}),
	(recalculate_payment_schedule, {"sales_invoice_name": "_Test"}),
	(get_supplier_vat_from_json, {"invoice_data": {}}),
	(get_invoice_number_from_json, {"invoice_data": {}}),
	(get_invoice_lines_from_json, {"invoice_data": {}}),
	(
		get_items_by_supplier,
		{"doctype": "Item", "txt": "", "searchfield": "name", "start": 0, "page_len": 20, "filters": {}},
	),
	(
		create_supplier_item,
		{
			"item_name": "_Test",
			"item_group": "_Test",
			"uom": "Nos",
			"expense_account": "_Test",
			"company": "_Test",
		},
	),
	(find_matching_items, {"supplier_name": "_Test", "invoice_lines": []}),
	(get_open_purchase_documents_summary, {"supplier_vat": "_Test"}),
	(
		create_purchase_invoice_from_document,
		{"doc_name": "_Test", "doctype": "Purchase Order", "bill_no": "1", "fattura_sdi_name": "_Test"},
	),
)


class TestPermessiMetodi(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		for doctype in DOCUMENTI:
			# La sola riga, senza le regole di ERPNext: al controllo del permesso basta
			frappe.get_doc({"doctype": doctype, "name": "_Test"}).db_insert()

	def test_senza_permessi_si_viene_rifiutati(self):
		# Guest non ha permessi sui documenti: basta a provare che il controllo c'è ed è il primo passo
		with self.set_user("Guest"):
			for metodo, argomenti in OSTILI:
				with self.subTest(metodo=metodo.__name__), self.assertRaises(frappe.PermissionError):
					metodo(**argomenti)

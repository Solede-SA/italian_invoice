"""Test routing webhook SDI: ricevute di conservazione per fatture passive, e il controllo di chi consegna
l'avviso, chiamato con l'azienda a cui l'avviso si riferisce prima di toccare i dati."""

from unittest.mock import Mock

import frappe
from frappe.tests import IntegrationTestCase

from italian_invoice.utilities.fatture import handle_sdi_webhook

UUID_PASSIVA = "test-uuid-passiva-0001"


def _receipt_payload(uuid):
	return {
		"data": {
			"object_id": uuid,
			"invoice_uuid": uuid,
			"status": "stored",
			"created_at": "2026-07-21T13:25:11+00:00",
			"updated_at": "2026-07-21T13:26:18+00:00",
			"receipt_received_at": "2026-07-21T13:26:18+00:00",
		},
		"event": "legal-storage-receipt",
	}


def _fattura_passiva(company=None):
	fattura = frappe.get_doc({
		"doctype": "Fattura Fornitori SDI",
		"uuid": UUID_PASSIVA,
		"company": company,
		"denominazione_fornitore": "Fornitore Test",
		"partita_iva_fornitore": "01234567890",
		"via_webhook": 1,
	})
	fattura.flags.ignore_links = True  # l'azienda di prova è solo un nome
	return fattura.insert()


class TestLegalStorageReceiptRouting(IntegrationTestCase):
	def test_receipt_per_fattura_passiva_registra_conservazione(self):
		fattura = _fattura_passiva()

		result = handle_sdi_webhook("legal_storage_receipt", _receipt_payload(UUID_PASSIVA), Mock())

		self.assertTrue(result["success"])
		fattura.reload()
		self.assertEqual(fattura.conservata, 1)
		self.assertIsNotNone(fattura.data_conservazione)

	def test_receipt_con_uuid_sconosciuto_fallisce(self):
		with self.assertRaises(frappe.ValidationError):
			handle_sdi_webhook("legal_storage_receipt", _receipt_payload("uuid-inesistente-9999"), Mock())


class TestChiConsegnaLAvviso(IntegrationTestCase):
	"""Il controllo riceve l'azienda dell'avviso; se rifiuta, l'avviso non lascia traccia nei dati."""

	def setUp(self):
		self.rifiuta = Mock(side_effect=frappe.PermissionError)

	def test_ricevuta_di_una_fattura_passiva(self):
		fattura = _fattura_passiva("_Azienda di prova")
		with self.assertRaises(frappe.PermissionError):
			handle_sdi_webhook("legal_storage_receipt", _receipt_payload(UUID_PASSIVA), self.rifiuta)
		self.rifiuta.assert_called_once_with("_Azienda di prova")
		fattura.reload()
		self.assertEqual(fattura.conservata, 0)

	def test_fattura_passiva_in_arrivo(self):
		"""L'azienda la dice l'avviso stesso (la partita IVA del destinatario): è qui che una fattura inventata
		finirebbe nella contabilità di un'altra azienda."""
		# Qui l'azienda deve esistere davvero: il gestore la cerca per partita IVA e ne carica il documento.
		company = frappe.db.get_value("Company", {}, "name")
		self.assertTrue(company, "serve almeno un'azienda sul sito di prova")
		frappe.db.set_value("Company", company, "tax_id", "99999999999")
		avviso = {"cessionario_committente": {"dati_anagrafici": {"id_fiscale_iva": {"id_codice": "99999999999"}}}}
		prima = frappe.db.count("Fattura Fornitori SDI")
		with self.assertRaises(frappe.PermissionError):
			handle_sdi_webhook("supplier_invoice", avviso, self.rifiuta)
		self.rifiuta.assert_called_once_with(company)
		self.assertEqual(frappe.db.count("Fattura Fornitori SDI"), prima)

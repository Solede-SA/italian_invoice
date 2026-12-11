"""Riferimento normativo della riga tasse: DPR 633/72 fino al 31/12/2026, Testo unico IVA dal 01/01/2027,
scelto sulla data del documento."""

import frappe
from frappe.tests import IntegrationTestCase

from italian_invoice.install import DESCRIZIONI_TESTO_UNICO_IVA
from italian_invoice.utilities.fatture import xml_tax_exemption_law
from italian_invoice.utilities.riferimento_normativo import riferimento_normativo, set_riferimenti_normativi

VECCHIO = "Art. 8, comma 1, lettera c), D.P.R. 633/1972"
NUOVO = "Art. 45, comma 1, lettera d), D.Lgs. 10/2026"


def _doc(posting_date, *motivi):
	return frappe._dict(
		posting_date=posting_date,
		taxes=[frappe._dict(custom_motivo_esenzione_iva=motivo) for motivo in motivi],
	)


class TestRiferimentoNormativo(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.savepoint("riferimento")
		self.addCleanup(frappe.db.rollback, save_point="riferimento")
		self._motivo("_PROVA", descrizione=NUOVO, descrizione_fino_al_2026=VECCHIO)

	def _motivo(self, codice, **campi):
		frappe.get_doc({"doctype": "Motivo esenzione IVA", "codice": codice, **campi}).insert(
			ignore_permissions=True
		)

	def test_fino_al_2026_il_testo_precedente(self):
		self.assertEqual(riferimento_normativo("_PROVA", "2026-12-31"), VECCHIO)

	def test_dal_2027_il_testo_unico(self):
		self.assertEqual(riferimento_normativo("_PROVA", "2027-01-01"), NUOVO)

	def test_conta_la_data_del_documento(self):
		# La nota di credito del 2027 su una fattura del 2026 cita il Testo unico; la riga senza motivo resta vuota.
		for data, atteso in (("2026-12-15", VECCHIO), ("2027-01-20", NUOVO)):
			doc = _doc(data, "_PROVA", None)
			set_riferimenti_normativi(doc)
			self.assertEqual([tax.custom_riferimento_normativo for tax in doc.taxes], [atteso, None], data)

	def test_testo_mancante_errore(self):
		self._motivo("_PROVA_NUOVO", descrizione="Creato dopo il passaggio")
		self.assertEqual(riferimento_normativo("_PROVA_NUOVO", "2027-03-01"), "Creato dopo il passaggio")
		with self.assertRaises(frappe.ValidationError):
			riferimento_normativo("_PROVA_NUOVO", "2026-12-31")

	def test_testi_nuovi_dentro_lo_schema(self):
		# RiferimentoNormativo è String100LatinType: al massimo 100 caratteri, solo Latin-1.
		for codice, testo in DESCRIZIONI_TESTO_UNICO_IVA.items():
			self.assertLessEqual(len(testo), 100, codice)
			self.assertEqual(
				xml_tax_exemption_law(frappe._dict(custom_riferimento_normativo=testo)), testo, codice
			)

	def test_xml_senza_caratteri_fuori_latin1(self):
		tax = frappe._dict(custom_riferimento_normativo="non imponibili – cessioni intracomunitarie")
		self.assertEqual(xml_tax_exemption_law(tax), "non imponibili - cessioni intracomunitarie")
		self.assertEqual(xml_tax_exemption_law(frappe._dict(custom_riferimento_normativo=None)), "")

"""Testo unico IVA (D.Lgs. 10/2026), dal 01/01/2027: ogni «Motivo esenzione IVA» conserva il testo in vigore fino
al 31/12/2026 e i motivi che citano un articolo ricevono quello nuovo. La riga tasse sceglie per data della
fattura (utilities/riferimento_normativo), quindi i documenti già emessi non cambiano."""

import frappe

from italian_invoice.install import DESCRIZIONI_TESTO_UNICO_IVA


def execute():
	# Refuso dell'installazione originale (N6.7), corretto prima di copiarlo nel testo storico.
	frappe.db.sql(
		"update `tabMotivo esenzione IVA` set descrizione = concat('i', descrizione) where descrizione like 'nversione%'"
	)
	frappe.db.sql("update `tabMotivo esenzione IVA` set descrizione_fino_al_2026 = descrizione")
	for codice, descrizione in DESCRIZIONI_TESTO_UNICO_IVA.items():
		frappe.db.set_value("Motivo esenzione IVA", codice, "descrizione", descrizione)

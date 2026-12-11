"""Riferimento normativo delle righe tasse, scelto in base alla data della fattura.

Dal 1° gennaio 2027 il Testo unico IVA (D.Lgs. 10/2026) sostituisce il DPR 633/72: gli articoli citati
cambiano numero, le fatture già emesse restano com'erano. Il «Motivo esenzione IVA» tiene i due testi e la
riga tasse prende quello valido alla data del documento, anche per operazioni dell'anno prima: `posting_date`,
la stessa che va in <Data> dell'XML per le fatture di vendita e per le autofatture dagli acquisti.
"""

import frappe
from frappe import _
from frappe.utils import formatdate, getdate

DECORRENZA_TESTO_UNICO_IVA = getdate("2027-01-01")


def riferimento_normativo(motivo, data_fattura):
	campo = (
		"descrizione" if getdate(data_fattura) >= DECORRENZA_TESTO_UNICO_IVA else "descrizione_fino_al_2026"
	)
	testo = frappe.db.get_value("Motivo esenzione IVA", motivo, campo)
	if not testo:
		frappe.throw(
			_("Motivo esenzione IVA {0}: manca la descrizione valida per un documento del {1}.").format(
				motivo, formatdate(data_fattura)
			)
		)
	return testo


def set_riferimenti_normativi(doc, method=None):
	for tax in doc.taxes:
		motivo = tax.custom_motivo_esenzione_iva
		tax.custom_riferimento_normativo = riferimento_normativo(motivo, doc.posting_date) if motivo else None

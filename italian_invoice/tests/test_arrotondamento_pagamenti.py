"""Arrotondamento automatico dei pagamenti (crud_events/payment_entry.handle_rounding).

Bug di partenza (01/12/2026): le commissioni Stripe «Billing - Usage Fee» da 0,26 €, pagamenti senza fattura che la
fattura del mese chiude dopo, prendevano una riga di arrotondamento da −0,26 € e restavano con 0,52 € non allocati:
la fattura Stripe di novembre non è nata perché i pagamenti non tornavano con il riepilogo di Stripe. Due difetti:
l'arrotondamento toccava anche gli acconti e il segno della riga era quello degli incassi anche per i pagamenti.
Pagamenti in memoria, impostazioni della società sostituite."""

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from italian_invoice.crud_events.payment_entry import handle_rounding

ARROTONDAMENTI = "Arrotondamenti - _TIIC"
IMPOSTAZIONI = {"payment_rounding_threshold": 0.50, "round_off_account": ARROTONDAMENTI, "cost_center": "Principale - _TIIC"}


def _pagamento(tipo, importo, fattura=0):
	"""Un pagamento («Pay») o un incasso («Receive») di `importo`, su una fattura da `fattura` (0 = nessuna)."""
	allocato = min(importo, fattura) if fattura else 0
	pagamento = frappe.get_doc({
		"doctype": "Payment Entry", "payment_type": tipo, "company": "_Test Italian Invoice Company",
		"party_type": "Supplier" if tipo == "Pay" else "Customer", "party": "Controparte di prova",
		"paid_amount": importo, "received_amount": importo, "base_paid_amount": importo, "base_received_amount": importo,
		"source_exchange_rate": 1, "target_exchange_rate": 1,
		"total_allocated_amount": allocato, "base_total_allocated_amount": allocato,
		"references": [{
			"reference_doctype": "Purchase Invoice" if tipo == "Pay" else "Sales Invoice", "reference_name": "FATTURA-PROVA",
			"outstanding_amount": fattura, "allocated_amount": allocato,
		}] if fattura else [],
	})
	pagamento.set_unallocated_amount()
	pagamento.set_difference_amount()
	return pagamento


class TestArrotondamentoPagamenti(UnitTestCase):
	def _arrotonda(self, pagamento):
		with patch.object(frappe, "get_value", side_effect=lambda doctype, nome, campo: IMPOSTAZIONI[campo]), \
				patch.object(frappe, "msgprint"):
			handle_rounding(pagamento, "validate")
		righe = [round(r.amount, 2) for r in pagamento.deductions if r.account == ARROTONDAMENTI]
		return righe, round(pagamento.unallocated_amount, 2), round(pagamento.difference_amount, 2)

	def test_acconto_senza_fattura_resta_com_e(self):
		self.assertEqual(self._arrotonda(_pagamento("Pay", 0.26)), ([], 0.26, 0))

	def test_pagamento_poco_piu_della_fattura(self):
		self.assertEqual(self._arrotonda(_pagamento("Pay", 100.20, fattura=100)), ([0.20], 0, 0))

	def test_incasso_poco_piu_della_fattura(self):
		self.assertEqual(self._arrotonda(_pagamento("Receive", 100.20, fattura=100)), ([-0.20], 0, 0))

	def test_pagamento_poco_meno_della_fattura(self):
		pagamento = _pagamento("Pay", 99.80, fattura=100)
		pagamento.references[0].allocated_amount = 100  # come fa adjust_allocated_amount_for_rounding
		pagamento.total_allocated_amount = pagamento.base_total_allocated_amount = 100
		pagamento.set_unallocated_amount()
		pagamento.set_difference_amount()
		self.assertEqual(self._arrotonda(pagamento), ([-0.20], 0, 0))

	def test_oltre_la_soglia_niente_riga(self):
		self.assertEqual(self._arrotonda(_pagamento("Pay", 101, fattura=100))[0], [])

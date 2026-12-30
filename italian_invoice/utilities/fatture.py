import html
import json
import re

import frappe
from frappe import _
from frappe.utils import convert_utc_to_system_timezone, cstr, flt, get_datetime, strip_html
from frappe.utils.file_manager import remove_file

from italian_invoice.validation import ValidationErrorFormatter, XMLInvoiceValidator

# Trattino morbido, spazio unificatore, spazi a larghezza zero, BOM
INVISIBLE_CHARS = re.compile("[\u00ad\u00a0\u200b-\u200d\ufeff]")

# Costanti per percorsi JSON fatture elettroniche
JSON_PATHS = {
	"payload": [
		["data", "data", "invoice", "payload"],
		["data", "invoice", "payload"],
		["invoice", "payload"],
		["payload"],
	],
	# Quando il provider ha ricevuto la fattura dal Sistema di Interscambio (ISO con fuso, UTC)
	"ricevuta": [
		["data", "data", "invoice", "created_at"],
		["data", "invoice", "created_at"],
		["invoice", "created_at"],
	],
	"fattura_body": [
		["data", "data", "invoice", "payload", "fattura_elettronica_body"],
		["data", "invoice", "payload", "fattura_elettronica_body"],
		["invoice", "payload", "fattura_elettronica_body"],
		["invoice", "fattura_elettronica_body"],
		["fattura_elettronica_body"],
	],
	"supplier_vat": [
		[
			"data",
			"data",
			"invoice",
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_codice",
		],
		[
			"data",
			"invoice",
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_codice",
		],
		[
			"invoice",
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_codice",
		],
		[
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_codice",
		],
		[
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_codice",
		],
		["cedente_prestatore", "dati_anagrafici", "id_fiscale_iva", "id_codice"],
	],
	"cedente_prestatore": [
		[
			"data",
			"data",
			"invoice",
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
		],
		[
			"data",
			"invoice",
			"payload",
			"fattura_elettronica_header",
			"cedente_prestatore",
		],
		["invoice", "payload", "fattura_elettronica_header", "cedente_prestatore"],
		["payload", "fattura_elettronica_header", "cedente_prestatore"],
		["fattura_elettronica_header", "cedente_prestatore"],
		["cedente_prestatore"],
	],
}


def get_value_from_json_paths(dati_fattura, paths):
	"""
	Funzione DRY generica per estrarre valori dal JSON provando diversi percorsi

	Args:
	    dati_fattura: JSON della fattura (str o dict)
	    paths: Lista di percorsi da provare (lista di liste)

	Returns:
	    Il primo valore trovato o None
	"""
	if not dati_fattura:
		return None

	try:
		dati = json.loads(dati_fattura) if isinstance(dati_fattura, str) else dati_fattura

		for path in paths:
			obj = dati
			for key in path:
				obj = obj.get(key, {})
				if not obj:
					break

			if obj:
				return obj

		return None
	except Exception:
		return None


def get_invoice_payload(invoice_data):
	"""Estrae il payload della fattura dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	# Se i dati sono già il payload (fattura_elettronica_header al top level)
	if isinstance(invoice_data, dict) and "fattura_elettronica_header" in invoice_data:
		return invoice_data

	result = get_value_from_json_paths(invoice_data, JSON_PATHS["payload"])
	if not result:
		frappe.throw("Impossibile estrarre il payload dalla struttura JSON")
	return result


def ora_del_sito(timestamp):
	"""Timestamp ISO con fuso (UTC) → datetime naive nel fuso del sito, come lo salva MariaDB."""
	return convert_utc_to_system_timezone(get_datetime(timestamp)).replace(tzinfo=None)


def data_ricezione(invoice_data):
	"""Il giorno, nel fuso del sito, in cui la fattura ricevuta è arrivata dal Sistema di Interscambio: è la data di
	registrazione della fattura di acquisto (l'IVA si detrae nel mese in cui la fattura si riceve)."""
	ricevuta = get_value_from_json_paths(invoice_data, JSON_PATHS["ricevuta"])
	if not ricevuta:
		frappe.throw(
			_("La fattura ricevuta non porta il momento di arrivo dal Sistema di Interscambio (created_at).")
		)
	return ora_del_sito(ricevuta).date()


def get_fattura_body(invoice_data):
	"""Estrae il fattura_elettronica_body dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	# Se i dati hanno fattura_elettronica_body al top level
	if isinstance(invoice_data, dict) and "fattura_elettronica_body" in invoice_data:
		body = invoice_data["fattura_elettronica_body"]
		return body[0] if isinstance(body, list) and len(body) > 0 else body

	result = get_value_from_json_paths(invoice_data, JSON_PATHS["fattura_body"])
	if not result:
		frappe.throw("Impossibile estrarre il body dalla struttura JSON")
	return result[0] if isinstance(result, list) and len(result) > 0 else result


@frappe.whitelist()
def get_supplier_vat_from_json(invoice_data: str | dict | None):
	"""La P.IVA del fornitore per il modulo della fattura ricevuta."""
	frappe.has_permission("Fattura Fornitori SDI", "read", throw=True)
	return _get_supplier_vat(invoice_data)


def _get_supplier_vat(invoice_data):
	"""Estrae la P.IVA del fornitore dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	result = get_value_from_json_paths(invoice_data, JSON_PATHS["supplier_vat"])
	if not result:
		frappe.throw("Impossibile estrarre la P.IVA del fornitore dal JSON")
	return result


def get_cedente_prestatore_from_json(invoice_data: str | dict | None):
	"""Estrae i dati completi del cedente prestatore dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	result = get_value_from_json_paths(invoice_data, JSON_PATHS["cedente_prestatore"])
	if not result:
		frappe.throw("Impossibile estrarre il cedente prestatore dal JSON")
	return result


@frappe.whitelist()
def get_invoice_number_from_json(invoice_data: str | dict | None):
	"""Il numero fattura per il modulo della fattura ricevuta."""
	frappe.has_permission("Fattura Fornitori SDI", "read", throw=True)
	return _get_invoice_number(invoice_data)


def _get_invoice_number(invoice_data):
	"""Estrae il numero fattura dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	body = get_fattura_body(invoice_data)
	if not body:
		frappe.throw("Impossibile estrarre il numero fattura dal JSON")

	numero = body.get("dati_generali", {}).get("dati_generali_documento", {}).get("numero")
	if not numero:
		frappe.throw("Numero fattura non trovato nel JSON")

	return numero


@frappe.whitelist()
def get_invoice_lines_from_json(invoice_data: str | dict | None):
	"""Estrae le linee fattura dal JSON"""
	frappe.has_permission("Fattura Fornitori SDI", "read", throw=True)
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	body = get_fattura_body(invoice_data)
	if not body:
		frappe.throw("Impossibile estrarre le linee fattura dal JSON")

	lines = body.get("dati_beni_servizi", {}).get("dettaglio_linee", [])
	if not lines:
		frappe.throw("Nessuna linea fattura trovata nel JSON")

	return lines


def get_codice_articolo_from_line(line):
	"""
	Estrae il codice articolo fornitore dalla riga fattura.
	Nel FatturaPA il campo codice_articolo è un array:
	[{"tipo_codice": "FORNITORE", "codice_valore": "ABC123"}]

	Returns:
	    Il primo codice_valore trovato, o None
	"""
	codice_articolo = line.get("codice_articolo")
	if not codice_articolo:
		return None

	if isinstance(codice_articolo, list) and len(codice_articolo) > 0:
		return codice_articolo[0].get("codice_valore")

	if isinstance(codice_articolo, dict):
		return codice_articolo.get("codice_valore")

	return None


def get_invoice_total_from_json(invoice_data):
	"""Estrae l'importo totale imponibile dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	body = get_fattura_body(invoice_data)
	if not body:
		return None

	riepilogo = body.get("dati_beni_servizi", {}).get("dati_riepilogo", [])
	if not riepilogo:
		return None

	try:
		totale = sum(float(riga.get("imponibile_importo", 0)) for riga in riepilogo)
		return totale
	except Exception:
		return None


def get_document_type_from_json(invoice_data):
	"""Estrae il tipo documento (TD01, TD04, ecc.) dal JSON"""
	if isinstance(invoice_data, str):
		invoice_data = json.loads(invoice_data)

	body = get_fattura_body(invoice_data)
	if not body:
		return None

	return body.get("dati_generali", {}).get("dati_generali_documento", {}).get("tipo_documento")


def get_prefixed_company_tax_id(company_tax_id):
	return company_tax_id if company_tax_id.startswith("IT") else "IT" + company_tax_id


def clean_phone(s):
	if s is None:
		return s
	# Rimuove le parentesi mantenendo gli spazi
	s = re.sub(r"[()]", "", s)
	# Rimuove i numeri tra + e il primo spazio successivo
	s = re.sub(r"\+\d+\s", "", s)
	# Rimuove tutti i caratteri non numerici
	s = re.sub(r"\D", "", s)
	return s


def get_billing_address(doc, invoice):
	if doc.doctype == "Customer":
		return frappe.get_doc("Address", invoice.customer_address)

	if doc.doctype == "Supplier":
		return frappe.get_doc("Address", invoice.supplier_address)

	if doc.doctype == "Company":
		# Indirizzo del CedentePrestatore SCOPATO alla company della fattura (via Dynamic Link): su un
		# sito multi-company un filtro globale `is_your_company_address` pescherebbe l'indirizzo di
		# un'ALTRA azienda → mittente errato in fattura.
		address = frappe.get_all(
			"Address",
			filters=[
				["Dynamic Link", "link_doctype", "=", "Company"],
				["Dynamic Link", "link_name", "=", doc.name],
				["Address", "is_your_company_address", "=", 1],
			],
			fields=["*"],
			order_by="is_primary_address desc",  # se l'azienda ha più indirizzi aziendali, preferisci il primario
			limit=1,
		)

		if not address:
			frappe.throw(
				frappe._(
					"Nessun indirizzo di fatturazione trovato per l'azienda {0}. "
					"Configurare un Address con 'Is Your Company Address' abilitato."
				).format(doc.name)
			)

		return address[0]


def get_company_data(doc):
	company = frappe.get_doc("Company", doc.company, as_dict=True)
	billing_address = get_billing_address(company, doc)

	company_data = {
		"country_code": "IT",
		"tax_id": company.tax_id,
		"fiscal_code": company.fiscal_code,
		"fiscal_regime": company.fiscal_regime,
		"contact": {
			"phone": clean_phone(company.phone_no),
			"email": company.email,
		},
		"registration_data": {
			"registration_number": company.registration_number,
			"registrar_office_province": company.registrar_office_province,
			"share_capital_amount": company.share_capital_amount,
			"no_of_members": company.no_of_members,
			"liquidation_state": company.liquidation_state,
		},
		"address": {
			"address_line1": billing_address.address_line1,
			"pincode": billing_address.pincode,
			"city": billing_address.city,
			"state_code": billing_address.state,
			"country_code": billing_address.country_code,
		},
	}

	return company_data


def get_codice_destinatario(party):
	codice_destinatario = None
	if party.doctype == "Company":
		codice_destinatario = party.custom_codice_sistema_interscambio

	if party.doctype == "Customer":
		codice_destinatario = party.custom_codice_univoco

	return codice_destinatario


def get_party_name(party):
	name = None
	if party.doctype == "Company":
		name = party.company_name

	if party.doctype == "Customer":
		name = party.customer_name

	if party.doctype == "Supplier":
		name = party.supplier_name

	if name and len(name) > 80:
		name = name[:80]

	return name


def check_invisible_chars(party):
	"""Caratteri invisibili incollati da PDF o siti finirebbero in IdCodice."""
	for fieldname in ("tax_id", "fiscal_code"):
		if INVISIBLE_CHARS.search(party.get(fieldname) or ""):
			frappe.throw(
				_(
					"{0} {1}: il campo {2} contiene caratteri invisibili. Riscriverlo a mano in anagrafica."
				).format(_(party.doctype), party.name, _(party.meta.get_label(fieldname)))
			)


def get_xml_fiscal_code(party):
	"""CodiceFiscale del cessionario per l'XML, niente se è la copia della Partita IVA. Lo SDI verifica che Partita IVA e
	codice fiscale siano dello stesso soggetto (00324): per ditte individuali e associazioni con Partita
	IVA il codice fiscale è un altro, e la copia fa scartare la fattura."""
	if party.fiscal_code and party.fiscal_code == (party.tax_id or "").removeprefix("IT"):
		return None
	return party.fiscal_code


def get_xml_causale(doc):
	"""Causale per chi riceve la fattura: «già pagata» quando non resta niente da incassare. L'XML si
	rigenera a ogni invio, quindi vale lo stato del pagamento al momento dell'invio."""
	if doc.doctype == "Sales Invoice" and not doc.is_return and doc.outstanding_amount == 0:
		return "Fattura già pagata. Non effettuare pagamenti."
	return None


# String1000LatinType ammette solo Basic Latin + Latin-1: i caratteri frequenti fuori range con un equivalente leggibile, gli altri si tolgono.
XML_LATIN_SUBSTITUTIONS = str.maketrans(
	{
		"\u2019": "'",
		"\u2018": "'",
		"\u201c": '"',
		"\u201d": '"',
		"\u2013": "-",
		"\u2014": "-",
		"\u2026": "...",
		"\u20ac": "EUR",
	}
)
NON_LATIN1 = re.compile(r"[^\x00-\xff]")


def _to_latin1(text):
	"""Testo per lo schema: solo Latin-1 e spazi singoli (xs:normalizedString non ammette a capo e tab)."""
	return " ".join(NON_LATIN1.sub("", text.translate(XML_LATIN_SUBSTITUTIONS)).split())


def xml_line_description(item):
	"""<Descrizione> di riga: la descrizione della riga (periodi, riferimenti alla fattura stornata) senza HTML,
	in Latin-1 e al massimo 1000 caratteri; il nome articolo se è vuota. `&` lo codifica già il render."""
	text = _to_latin1(html.unescape(strip_html(item.description or ""))) or _to_latin1(item.item_name or "")
	return text[:1000].replace("<", "&lt;").replace(">", "&gt;")


def xml_tax_exemption_law(tax):
	"""<RiferimentoNormativo>: String100LatinType, solo Latin-1 come la descrizione di riga."""
	return _to_latin1(tax.custom_riferimento_normativo or "")


def is_bank_transfer(payment_term):
	"""Termine di pagamento a bonifico (MP05): solo lì vanno le coordinate bancarie, nell'XML e nel PDF
	(filtro Jinja del modello di stampa di solede_italia)."""
	return (payment_term.mode_of_payment_code or "").split("-")[0] == "MP05"


def get_xml_bank_account(payment_term, custom_bank_account):
	"""Conto del DettaglioPagamento, solo per il bonifico (MP05). Con la carta (MP08) l'IBAN fa credere a
	chi riceve la fattura di doverla ancora pagare (SINV/26/00223: il Desk mette il conto predefinito su
	ogni bozza aperta). ABI e CAB esistono solo per i conti italiani."""
	name = payment_term.bank_account or custom_bank_account
	if not is_bank_transfer(payment_term) or not name:
		return None
	bank_account = frappe.db.get_value("Bank Account", name, ["bank", "iban", "swift_number"], as_dict=True)
	if not bank_account.iban:
		frappe.throw(
			_("Il conto {0} non ha l'IBAN, che serve al bonifico nella fattura elettronica.").format(name)
		)
	if bank_account.iban.startswith("IT"):
		bank_account.abi, bank_account.cab = bank_account.iban[5:10], bank_account.iban[10:15]
	return bank_account


def get_party_data(party, invoice):
	check_invisible_chars(party)
	billing_address = get_billing_address(party, invoice)

	party_data = {
		"doctype": party.doctype,
		"fiscal_code": party.fiscal_code,
		"tax_id": party.tax_id,
		"recipient_code": get_codice_destinatario(party),
		"name": get_party_name(party),
		# Ramo "Individual" (Nome/Cognome nell'XML) solo per persone fisiche
		# senza Partita IVA: chi ha la Partita IVA passa da IdFiscaleIVA, gli
		# enti senza Partita IVA (associazioni, condomini, ...) restano
		# "Company" → solo CodiceFiscale + Denominazione.
		"type": (
			"Individual"
			if (not party.tax_id and getattr(party, "customer_type", None) == "Individual")
			else "Company"
		),
		"fiscal_regime": party.fiscal_regime if party.doctype == "Company" else None,
		"is_public_administration": (party.is_public_administration if party.doctype == "Customer" else None),
		"address": {
			"address_line1": billing_address.address_line1,
			"pincode": billing_address.pincode,
			"city": billing_address.city,
			"state_code": billing_address.state,
			"country_code": billing_address.country_code,
		},
		"contact": {
			"phone": clean_phone(billing_address.phone),
			"email": billing_address.email_id,
		},
		"custom_abilita_lettera_dintento": (
			party.custom_abilita_lettera_dintento if party.doctype == "Customer" else None
		),
		"custom_data_ricevuta_telematica": (
			party.custom_data_ricevuta_telematica if party.doctype == "Customer" else None
		),
		"custom_protocollo_ricezione": (
			party.custom_protocollo_ricezione if party.doctype == "Customer" else None
		),
	}

	return party_data


def get_cessionario_committente(doc):
	doctype = doc.doctype
	cessionario = None

	if doctype == "Sales Invoice":
		cessionario = frappe.get_doc("Customer", doc.customer, as_dict=True)
	elif doctype == "Purchase Invoice":
		cessionario = frappe.get_doc("Company", doc.company, as_dict=True)

	print("cessionario", cessionario)

	cessionario_committente = get_party_data(cessionario, doc)
	cessionario_committente["fiscal_code"] = get_xml_fiscal_code(cessionario)
	return cessionario_committente


def get_cedente_prestatore(doc):
	doctype = doc.doctype
	cedente = None

	if doctype == "Sales Invoice":
		cedente = frappe.get_doc("Company", doc.company, as_dict=True)
	elif doctype == "Purchase Invoice":
		cedente = frappe.get_doc("Supplier", doc.supplier, as_dict=True)

	cedente_prestatore = get_party_data(cedente, doc)
	return cedente_prestatore


def calculate_grand_total(tax_data):
	# grand total = imponibile (net) + imposta, entrambi gia' in valuta base (EUR).
	# taxable_amount NON va riconvertito: e' gia' base, come in calculate_net_total.
	total_tax = sum(value["tax_amount"] for value in tax_data.values())
	return calculate_net_total(tax_data) + total_tax


def calculate_net_total(tax_data):
	total = 0
	for key, value in tax_data.items():
		total += value["taxable_amount"]

	return total


def get_invoice_data(doc):
	company_data = get_company_data(doc)
	cessionario_committente = get_cessionario_committente(doc)
	cedente_prestatore = get_cedente_prestatore(doc)
	e_invoice_items = [item for item in doc.items]
	set_line_tax_rates(doc, e_invoice_items)

	# Add optional cbmedical fields if they exist
	for item in e_invoice_items:
		item.xml_description = xml_line_description(item)
		try:
			item.custom_rdm = frappe.db.get_value("Item", item.item_code, "custom_rdm")
		except Exception:
			item.custom_rdm = None

	for payment_term in doc.payment_schedule:
		payment_term.xml_bank_account = get_xml_bank_account(payment_term, doc.get("custom_bank_account"))

	tipo_di_documento = frappe.get_doc("Tipologia di documento e-Invoice", doc.custom_tipo_di_documento)

	if doc.return_against:
		returned_against_doc = frappe.get_doc("Sales Invoice", doc.return_against)

	transmission_format_code = "FPR12"
	if cessionario_committente["is_public_administration"] == 1:
		transmission_format_code = "FPA12"

	vat_collectability = doc.vat_collectability.split("-")[0] if hasattr(doc, "vat_collectability") else "I"
	tax_data = get_invoice_summary(e_invoice_items, doc.taxes, doc)
	set_line_exemption_reasons(e_invoice_items, tax_data)

	conversion_rate = doc.conversion_rate if hasattr(doc, "conversion_rate") else 1

	grand_total = calculate_grand_total(tax_data)

	data = {
		"conversion_rate": conversion_rate,
		"causale": get_xml_causale(doc),
		"transmission_format_code": transmission_format_code,
		"progressive_number": get_progressive_name(doc),
		"type_of_document": tipo_di_documento.codice,
		"currency": "EUR",
		"posting_date": doc.posting_date,
		"custom_bollo_virtuale": doc.custom_bollo_virtuale,
		"unamended_name": get_unamended_name(doc),
		"return_against_unamended": (
			get_unamended_name(returned_against_doc) if doc.return_against else None
		),
		"return_against_date": (returned_against_doc.posting_date if doc.return_against else None),
		"grand_total": grand_total,
		"rounded_total": doc.rounded_total,
		"additional_discount_percentage": doc.additional_discount_percentage,
		"discount_amount": doc.discount_amount,
		"net_total": doc.net_total,
		"total_taxes_and_charges": doc.total_taxes_and_charges,
		"company_data": company_data,
		"cessionario_committente": cessionario_committente,
		"cedente_prestatore": cedente_prestatore,
		"e_invoice_items": e_invoice_items,
		"tax_data": tax_data,
		"vat_collectability": vat_collectability,
		"payment_schedule": doc.payment_schedule,
		"apply_discount_on": doc.apply_discount_on,
		# "stamp_duty": doc.stamp_duty,
	}

	if doc.doctype == "Purchase Invoice":
		data["soggetto_emittente"] = "CC"
		data["bill_no"] = doc.bill_no
		data["bill_date"] = str(doc.bill_date)

	return data


# def update_itemised_tax_data(doc):
#     if not doc.taxes:
#         return

#     if doc.doctype == "Purchase Invoice":
#         return

#     itemised_tax = get_itemised_tax(doc.taxes)

#     for row in doc.items:
#         tax_rate = 0.0
#         if itemised_tax.get(row.item_code):
#             tax_rate = sum(
#                 [
#                     tax.get("tax_rate", 0)
#                     for d, tax in itemised_tax.get(row.item_code).items()
#                 ]
#             )

#         row.tax_rate = flt(tax_rate, row.precision("tax_rate"))
#         row.tax_amount = flt(
#             (row.net_amount * tax_rate) / 100, row.precision("net_amount")
#         )
#         row.total_amount = flt(
#             (row.net_amount + row.tax_amount), row.precision("total_amount")
#         )


# @frappe.whitelist()
# def export_invoices(filters=None):
#     frappe.has_permission("Sales Invoice", throw=True)

#     invoices = frappe.get_all(
#         "Sales Invoice",
#         filters=get_conditions(filters),
#         fields=["name", "company_tax_id"],
#     )

#     attachments = get_e_invoice_attachments(invoices)

#     zip_filename = "{0}-einvoices.zip".format(
#         frappe.utils.get_datetime().strftime("%Y%m%d_%H%M%S")
#     )

#     download_zip(attachments, zip_filename)


# def prepare_invoice(invoice, progressive_number):
#     # set CEDENTE information
#     cedente = get_cedente_prestatore(invoice)
#     cedenteAddress = get_billing_address (cedente)

#     invoice.progressive_number = progressive_number
#     invoice.unamended_name = get_unamended_name(invoice)
#     invoice.company_data = cedente
#     invoice.company_address_data = cedenteAddress
#     invoice.type_of_document = invoice.custom_tipo_di_documento

#     # # set cessionario information
#     cessionario = get_cessionario_committente(invoice)
#     cessionarioAddress = get_billing_address(cessionario)
#     invoice.customer_data = cessionario
#     invoice.customer_address_data = cessionarioAddress
#     invoice.transmission_format_code = "FPR12"

#     if invoice.doctype == "Sales Invoice":
#         if invoice.shipping_address_name:
#             invoice.shipping_address_data = frappe.get_doc(
#                 "Address", invoice.shipping_address_name
#             )

#         if invoice.customer_data.is_public_administration:
#             invoice.transmission_format_code = "FPA12"

#     invoice.e_invoice_items = [item for item in invoice.items]
#     tax_data = get_invoice_summary(invoice.e_invoice_items, invoice.taxes)
#     invoice.tax_data = tax_data

#     # Check if stamp duty (Bollo) of 2 EUR exists.
#     stamp_duty_charge_row = next(
#         (
#             tax
#             for tax in invoice.taxes
#             if tax.charge_type == "Actual" and tax.tax_amount == 2.0
#         ),
#         None,
#     )
#     if stamp_duty_charge_row:
#         invoice.stamp_duty = stamp_duty_charge_row.tax_amount

#     for item in invoice.e_invoice_items:
#         if item.tax_rate == 0.0 and item.tax_amount == 0.0 and tax_data.get("0.0"):
#             item.tax_exemption_reason = tax_data["0.0"]["tax_exemption_reason"]

#     if invoice.doctype == "Sales Invoice":
#         customer_po_data = {}
#         for d in invoice.e_invoice_items:
#             if (
#                 d.customer_po_no
#                 and d.customer_po_date
#                 and d.customer_po_no not in customer_po_data
#             ):
#                 customer_po_data[d.customer_po_no] = d.customer_po_date

#         invoice.customer_po_data = customer_po_data

#     return invoice


# def get_conditions(filters):
#     filters = json.loads(filters)

#     conditions = {"docstatus": 1, "company_tax_id": ("!=", "")}

#     if filters.get("company"):
#         conditions["company"] = filters["company"]
#     if filters.get("customer"):
#         conditions["customer"] = filters["customer"]

#     if filters.get("from_date"):
#         conditions["posting_date"] = (">=", filters["from_date"])
#     if filters.get("to_date"):
#         conditions["posting_date"] = ("<=", filters["to_date"])

#     if filters.get("from_date") and filters.get("to_date"):
#         conditions["posting_date"] = (
#             "between",
#             [filters.get("from_date"), filters.get("to_date")],
#         )

#     return conditions


# def download_zip(files, output_filename):
#     import zipfile

#     zip_stream = io.BytesIO()
#     with zipfile.ZipFile(zip_stream, "w", zipfile.ZIP_DEFLATED) as zip_file:
#         for file in files:
#             file_path = frappe.utils.get_files_path(
#                 file.file_name, is_private=file.is_private
#             )

#             zip_file.write(file_path, arcname=file.file_name)

#     frappe.local.response.filename = output_filename
#     frappe.local.response.filecontent = zip_stream.getvalue()
#     frappe.local.response.type = "download"
#     zip_stream.close()


def is_vat_tax(tax):
	"""Esclusi bollo (importo fisso) e storno Deduct del reverse charge."""
	return tax.charge_type != "Actual" and tax.get("add_deduct_tax") != "Deduct"


def set_line_tax_rates(doc, items):
	"""AliquotaIVA di riga da item_wise_tax_details, come DatiRiepilogo: sulla
	Purchase Invoice ERPNext non compila tax_rate. Solo in memoria."""
	vat_rows = {tax.name for tax in doc.taxes if is_vat_tax(tax)}
	for item in items:
		rates = {
			flt(row.rate)
			for row in doc.item_wise_tax_details
			if row.item_row == item.name and row.tax_row in vat_rows and row.rate
		}
		if len(rates) > 1:
			frappe.throw(
				_(
					"Riga {0} ({1}): più aliquote IVA ({2}), la fattura elettronica ne ammette una per riga"
				).format(item.idx, item.item_code, ", ".join(cstr(rate) for rate in sorted(rates)))
			)
		item.tax_rate = rates.pop() if rates else 0.0


def set_line_exemption_reasons(items, tax_data):
	"""Natura delle righe a 0% senza una propria: quella del riepilogo (SdI 00400)."""
	zero_rate_summary = next((data for rate, data in tax_data.items() if not flt(rate)), {})
	for item in items:
		if item.tax_rate or item.get("custom_motivo_esenzione_iva"):
			continue
		if not zero_rate_summary.get("tax_exemption_reason"):
			frappe.throw(
				_(
					"Riga {0} ({1}): IVA a 0% senza Natura. Impostare il motivo di esenzione sulla riga tasse."
				).format(item.idx, item.item_code)
			)
		item.custom_motivo_esenzione_iva = zero_rate_summary["tax_exemption_reason"]


def get_invoice_summary(items, taxes, doc):
	summary_data = frappe._dict()
	for tax in taxes:
		if not is_vat_tax(tax):
			continue

		# Charges to appear as items in the e-invoice.
		if tax.charge_type in ["On Previous Row Total", "On Previous Row Amount"]:
			reference_row = next((row for row in taxes if row.idx == int(tax.row_id or 0)), None)
			if reference_row:
				items.append(
					frappe._dict(
						idx=len(items) + 1,
						item_code=reference_row.description,
						item_name=reference_row.description,
						description=reference_row.description,
						rate=reference_row.tax_amount,
						qty=1.0,
						amount=reference_row.tax_amount,
						stock_uom=frappe.db.get_single_value("Stock Settings", "stock_uom") or _("Nos"),
						tax_rate=tax.rate * 1,
						tax_amount=(reference_row.tax_amount * tax.rate) / 100,
						net_amount=reference_row.tax_amount,
						taxable_amount=reference_row.tax_amount,
						item_tax_rate={tax.account_head: tax.rate * 1},
						charges=True,
					)
				)

		# Check item tax rates if tax rate is zero.
		if tax.rate == 0:
			for item in items:
				item_tax_rate = item.item_tax_rate
				if isinstance(item.item_tax_rate, str):
					item_tax_rate = json.loads(item.item_tax_rate)

				if item_tax_rate and tax.account_head in item_tax_rate:
					key = cstr(item_tax_rate[tax.account_head])
					if key not in summary_data:
						summary_data.setdefault(
							key,
							{
								"tax_amount": 0.0,
								"taxable_amount": 0.0,
								"tax_exemption_reason": "",
								"tax_exemption_law": "",
							},
						)

					summary_data[key]["tax_amount"] += item.tax_amount
					summary_data[key]["taxable_amount"] += item.net_amount
					if key == "0.0":
						summary_data[key]["tax_exemption_reason"] = tax.custom_motivo_esenzione_iva
						summary_data[key]["tax_exemption_law"] = xml_tax_exemption_law(tax)

			if summary_data.get("0.0") and tax.charge_type in [
				"On Previous Row Total",
				"On Previous Row Amount",
			]:
				summary_data[key]["taxable_amount"] = tax.total

			if summary_data == {}:  # Implies that Zero VAT has not been set on any item.
				summary_data.setdefault(
					"0.0",
					{
						"tax_amount": 0.0,
						"taxable_amount": tax.total,
						"tax_exemption_reason": tax.custom_motivo_esenzione_iva,
						"tax_exemption_law": xml_tax_exemption_law(tax),
					},
				)

		else:
			tax_detail_rows = [
				row for row in doc.item_wise_tax_details if row.tax_row == tax.name and row.rate == tax.rate
			]
			if not tax_detail_rows:
				frappe.throw(
					f"La riga tasse '{tax.description}' non ha il dettaglio per item. Salvare la fattura prima di validare."
				)

			summary = summary_data.setdefault(cstr(tax.rate), {"tax_amount": 0.0, "taxable_amount": 0.0})
			for detail_row in tax_detail_rows:
				summary["tax_amount"] += detail_row.amount
				summary["taxable_amount"] += detail_row.taxable_amount

			for item in items:
				if item.get("charges"):
					summary["taxable_amount"] += item.taxable_amount

	return summary_data


# # Ensure payment details are valid for e-invoice.
# def sales_invoice_on_submit(doc, method):
#     # Validate payment details
#     if get_company_country(doc.company) not in [
#         "Italy",
#         "Italia",
#         "Italian Republic",
#         "Repubblica Italiana",
#     ]:
#         return

#     if not len(doc.payment_schedule):
#         frappe.throw(
#             _("Please set the Payment Schedule"),
#             title=_("E-Invoicing Information Missing"),
#         )
#     else:
#         for schedule in doc.payment_schedule:
#             if not schedule.mode_of_payment:
#                 frappe.throw(
#                     _(
#                         "Row {0}: Please set the Mode of Payment in Payment Schedule"
#                     ).format(schedule.idx),
#                     title=_("E-Invoicing Information Missing"),
#                 )
#             elif not frappe.db.get_value(
#                 "Mode of Payment", schedule.mode_of_payment, "mode_of_payment_code"
#             ):
#                 frappe.throw(
#                     _(
#                         "Row {0}: Please set the correct code on Mode of Payment {1}"
#                     ).format(schedule.idx, schedule.mode_of_payment),
#                     title=_("E-Invoicing Information Missing"),
#                 )

#     prepare_and_attach_invoice(doc)


# @frappe.whitelist()
# def generate_single_invoice(docname, doctype):
#     doc = frappe.get_doc(doctype, docname)
#     frappe.has_permission(doctype, doc=doc, throw=True)
#     e_invoice = prepare_and_attach_invoice(doc)

#     return e_invoice


# Delete e-invoice attachment on cancel.
# def sales_invoice_on_cancel(doc, method):
#     if get_company_country(doc.company) not in [
#         "Italy",
#         "Italia",
#         "Italian Republic",
#         "Repubblica Italiana",
#     ]:
#         return

#     for attachment in get_e_invoice_attachments(doc):
#         remove_file(
#             attachment.name, attached_to_doctype=doc.doctype, attached_to_name=doc.name
#         )


# def get_company_country(company):
#     return frappe.get_cached_value("Company", company, "country")


def get_e_invoice_attachments(doc):
	company_data = get_company_data(doc)
	company_tax_id = get_prefixed_company_tax_id(company_data["tax_id"])

	attachments = frappe.get_all(
		"File",
		fields=("name", "file_name", "attached_to_name", "is_private"),
		filters={
			"attached_to_name": doc.name,
			"attached_to_doctype": doc.doctype,
		},
	)

	out = []
	for attachment in attachments:
		if (
			attachment.file_name
			and attachment.file_name.endswith(".xml")
			and attachment.file_name.startswith(company_tax_id)
		):
			out.append(attachment)

	return out


# def validate_address(address_name):
#     fields = ["pincode", "city", "country_code"]
#     data = frappe.get_cached_value("Address", address_name, fields, as_dict=1) or {}

#     for field in fields:
#         if not data.get(field):
#             frappe.throw(
#                 _("Please set {0} for address {1}").format(
#                     field.replace("-", ""), address_name
#                 ),
#                 title=_("E-Invoicing Information Missing"),
#             )


def get_unamended_name(doc):
	attributes = ["naming_series", "amended_from"]
	for attribute in attributes:
		if not hasattr(doc, attribute):
			return doc.name

	unamended_name = doc.name

	if doc.amended_from:
		unamended_name = doc.amended_from.split("-")[0]

	return unamended_name


def get_progressive_name(doc):
	name = get_unamended_name(doc)
	return name.split("/")[-1][-10:]


# def set_state_code(doc, method):
#     if doc.get("country_code"):
#         doc.country_code = doc.country_code.upper()

#     if not doc.get("state"):
#         return

#     if not (
#         hasattr(doc, "state_code")
#         and doc.country
#         in ["Italy", "Italia", "Italian Republic", "Repubblica Italiana"]
#     ):
#         return

#     state_codes_lower = {key.lower(): value for key, value in state_codes.items()}

#     state = doc.get("state", "").lower()
#     if state_codes_lower.get(state):
#         doc.state_code = state_codes_lower.get(state)


# def get_progressive_name_and_number(doc, replace=False):
#     company_data = get_company_data(doc)
#     if replace:
#         for attachment in get_e_invoice_attachments(doc):
#             remove_file(
#                 attachment.name,
#                 attached_to_doctype=doc.doctype,
#                 attached_to_name=doc.name,
#             )
#             filename = attachment.file_name.split(".xml")[0]
#             return filename, filename.split("_")[1]

#     company_tax_id = (
#         company_data["tax_id"]
#         if company_data["tax_id"].startswith("IT")
#         else "IT" + company_data["tax_id"]
#     )
#     progressive_name = frappe.model.naming.make_autoname(company_tax_id + "_.#####")
#     progressive_number = progressive_name.split("_")[1]

#     return progressive_name, progressive_number


def get_e_invoice_file_name(doc):
	company_data = get_company_data(doc)
	company_tax_id = get_prefixed_company_tax_id(company_data["tax_id"])
	invoice_number = get_progressive_name(doc)
	return company_tax_id + "_" + invoice_number + ".xml"


def remove_e_invoice_attachments(doc):
	for attachment in get_e_invoice_attachments(doc):
		remove_file(attachment.name, attached_to_doctype=doc.doctype, attached_to_name=doc.name)


def prepare_and_attach_invoice(doc):
	remove_e_invoice_attachments(doc)
	invoice = get_invoice_data(doc)
	xml_filename = get_e_invoice_file_name(doc)

	invoice_xml = frappe.render_template(
		"italian_invoice/templates/fatture/new-e-invoice.xml",
		context={"doc": invoice},
		is_path=True,
	)

	invoice_xml = invoice_xml.replace("&", "&amp;")

	_file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": xml_filename,
			"attached_to_doctype": doc.doctype,
			"attached_to_name": doc.name,
			"is_private": True,
			"content": invoice_xml,
		}
	)
	_file.save()
	return _file


def validate_xml_content(xml_content: str, doc=None):
	"""
	Valida contenuto XML senza salvare file

	Args:
	    xml_content: Contenuto XML da validare
	    doc: Documento opzionale per contesto

	Returns:
	    Tuple (is_valid, report)
	"""
	validator = XMLInvoiceValidator()
	return validator.validate(xml_content, doc)


@frappe.whitelist()
def validate_invoice(docname: str, doctype: str):
	doc = frappe.get_doc(doctype, docname)
	frappe.has_permission(doctype, doc=doc, throw=True)

	# Genera e allega fattura
	e_invoice_fileDoc = prepare_and_attach_invoice(doc)
	xml_file = frappe.get_site_path("private", "files", e_invoice_fileDoc.file_name)

	# Leggi contenuto XML
	with open(xml_file, encoding="utf-8") as f:
		xml_content = f.read()

	# Valida con nuovo sistema
	validator = XMLInvoiceValidator()
	is_valid, report = validator.validate(xml_content, doc)

	if not is_valid:
		# Formatta e mostra errori
		ValidationErrorFormatter.show_validation_dialog(report)
		ValidationErrorFormatter.log_validation_errors(report, doc.name)

		# Solleva eccezione con sommario
		frappe.throw(
			_("Validazione fallita. {0}").format(report["summary"]),
			title=_("Errore di validazione fattura elettronica"),
		)

	return e_invoice_fileDoc.file_url


# Cache per provider SDI
_provider_cache = {}


def get_sdi_provider(company_name):
	"""
	Ottiene il provider SDI configurato per la company
	Con cache per evitare istanze multiple (DRY)
	"""
	if company_name in _provider_cache:
		return _provider_cache[company_name]

	company = frappe.get_doc("Company", company_name)
	provider_type = company.get("custom_sdi_provider", "OpenAPI")

	if provider_type == "OpenAPI":
		from italian_invoice.providers.openapi_provider import OpenAPIProvider

		provider = OpenAPIProvider()
	elif provider_type == "Manual":
		from italian_invoice.providers.manual_provider import ManualProvider

		provider = ManualProvider()
	else:
		# Provider custom
		provider_class = frappe.get_attr(provider_type)
		provider = provider_class()

	_provider_cache[company_name] = provider
	return provider


def identify_company_from_webhook_data(data):
	"""
	Identifica la company dai dati del webhook
	Cerca la partita IVA nei dati ricevuti
	"""
	print("=== WEBHOOK DATA RECEIVED ===")
	print(json.dumps(data, indent=2)[:2000])  # Primi 2000 caratteri per debug

	# Determina quale campo cercare in base al tipo di evento
	event_type = data.get("event", "")
	print(f"Event type: {event_type}")

	def get_nested_value(obj, path):
		return get_value_from_json_paths(obj, [path])

	# Controlla se è un'autofattura (TD17-TD19 o altro tipo specifico)
	tipo_documento = None
	try:
		# Prova a trovare il tipo documento
		invoice_data = data.get("data", {}).get("invoice", {})
		if not invoice_data:
			invoice_data = data.get("invoice", {})

		body = invoice_data.get("fattura_elettronica_body", [])
		if body and len(body) > 0:
			tipo_documento = (
				body[0].get("dati_generali", {}).get("dati_generali_documento", {}).get("tipo_documento", "")
			)
			print(f"Tipo documento: {tipo_documento}")
	except Exception:
		pass

	# Per autofatture (TD17-TD19) o quando il cedente è estero, cerchiamo in modi diversi
	is_autofattura = tipo_documento in ["TD17", "TD18", "TD19", "TD20"]

	# Controlla se il cedente è estero
	cedente_paese = None
	try:
		cedente_path = [
			"data",
			"invoice",
			"fattura_elettronica_header",
			"cedente_prestatore",
			"dati_anagrafici",
			"id_fiscale_iva",
			"id_paese",
		]
		cedente_paese = get_nested_value(data, cedente_path)
		if not cedente_paese:
			cedente_path = [
				"invoice",
				"fattura_elettronica_header",
				"cedente_prestatore",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_paese",
			]
			cedente_paese = get_nested_value(data, cedente_path)
	except Exception:
		pass

	is_foreign_supplier = cedente_paese and cedente_paese != "IT"
	print(
		f"Is autofattura: {is_autofattura}, Foreign supplier: {is_foreign_supplier}, Paese: {cedente_paese}"
	)

	if event_type == "customer-notification":
		if is_autofattura or is_foreign_supplier:
			# Per autofatture, cerchiamo nei dati di trasmissione o nel cessionario
			possible_paths = [
				# Prima prova nel codice trasmittente (chi ha inviato il file)
				[
					"data",
					"invoice",
					"fattura_elettronica_header",
					"dati_trasmissione",
					"id_trasmittente",
					"id_codice",
				],
				[
					"invoice",
					"fattura_elettronica_header",
					"dati_trasmissione",
					"id_trasmittente",
					"id_codice",
				],
				# Poi nel cessionario (per autofatture potrebbe essere la nostra azienda)
				[
					"data",
					"invoice",
					"fattura_elettronica_header",
					"cessionario_committente",
					"dati_anagrafici",
					"id_fiscale_iva",
					"id_codice",
				],
				[
					"invoice",
					"fattura_elettronica_header",
					"cessionario_committente",
					"dati_anagrafici",
					"id_fiscale_iva",
					"id_codice",
				],
			]
		else:
			# Per fatture normali, la nostra company è il CEDENTE (chi emette)
			possible_paths = [
				[
					"data",
					"invoice",
					"fattura_elettronica_header",
					"cedente_prestatore",
					"dati_anagrafici",
					"id_fiscale_iva",
					"id_codice",
				],
				[
					"invoice",
					"fattura_elettronica_header",
					"cedente_prestatore",
					"dati_anagrafici",
					"id_fiscale_iva",
					"id_codice",
				],
			]
	elif event_type == "supplier-invoice":
		# Per fatture fornitori, la nostra company è il CESSIONARIO (chi riceve)
		# Nota: supplier-invoice può avere la struttura con "payload"
		possible_paths = [
			# Con payload
			[
				"data",
				"invoice",
				"payload",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			[
				"invoice",
				"payload",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			# Senza payload (vecchio formato)
			[
				"data",
				"invoice",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			[
				"invoice",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
		]
	else:
		# Fallback: prova entrambi
		possible_paths = [
			# Prima prova come cedente (fatture attive)
			[
				"data",
				"invoice",
				"fattura_elettronica_header",
				"cedente_prestatore",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			[
				"invoice",
				"fattura_elettronica_header",
				"cedente_prestatore",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			# Poi come cessionario (fatture passive)
			[
				"data",
				"invoice",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
			[
				"invoice",
				"fattura_elettronica_header",
				"cessionario_committente",
				"dati_anagrafici",
				"id_fiscale_iva",
				"id_codice",
			],
		]

	# Aggiungi sempre i campi diretti come fallback
	possible_paths.extend([["company_tax_id"], ["fiscal_id"], ["tax_id"]])

	for path in possible_paths:
		tax_id = get_nested_value(data, path)
		print(f"Trying path {' -> '.join(path)}: {tax_id}")

		if tax_id:
			# Rimuovi prefisso IT se presente
			if isinstance(tax_id, str) and tax_id.startswith("IT"):
				tax_id = tax_id[2:]

			print(f"Searching for company with tax_id: {tax_id}")

			# Cerca la company
			company_list = frappe.get_list("Company", filters={"tax_id": tax_id})
			if company_list:
				print(f"✓ Company found: {company_list[0]['name']}")
				return frappe.get_doc("Company", company_list[0]["name"])
			else:
				print(f"✗ No company found with tax_id: {tax_id}")

	print("ERROR: Could not identify company from webhook data")
	print(f"Paths tried: {possible_paths}")
	frappe.throw("Impossibile identificare la Company dai dati webhook")


def register_legal_storage_on_supplier_invoice(fattura_passiva_name, receipt):
	"""Registra la ricevuta di conservazione su una fattura passiva.

	Il ciclo passivo non ha Transazione SDI: la ricevuta va marcata sulla
	Fattura Fornitori SDI identificata dall'UUID del webhook. La priorità dei
	campi timestamp è la stessa del ciclo attivo (handle_notification del
	provider): receipt_received_at, poi updated_at.
	"""
	doc = frappe.get_doc("Fattura Fornitori SDI", fattura_passiva_name)
	doc.conservata = 1
	doc.data_conservazione = ora_del_sito(receipt.get("receipt_received_at") or receipt["updated_at"])
	doc.save()
	return {
		"success": True,
		"message": f"Conservazione registrata su {fattura_passiva_name}",
	}


def handle_sdi_webhook(endpoint, data, check_company):
	"""
	Router centrale per webhook SDI
	Per customer-notification/customer_invoice/legal_storage_receipt: usa UUID per trovare la transazione esistente
	Per supplier-invoice: identifica la company dal cessionario

	`check_company(nome dell'azienda)` è il controllo di chi consegna l'avviso: viene chiamato con l'azienda a cui
	l'avviso si riferisce, prima di toccare qualsiasi dato, e lancia un errore se chi consegna non può farlo per
	quell'azienda. Senza, l'utente degli avvisi di un'azienda consegnerebbe avvisi anche per le altre del sito.
	"""
	try:
		if endpoint in [
			"customer_notification",
			"customer_invoice",
			"legal_storage_receipt",
		]:
			# Per notifiche e ricevute, l'UUID identifica univocamente la transazione
			uuid = None

			# Estrai UUID in base alla struttura del webhook
			if endpoint == "customer_notification":
				if "data" in data and "notification" in data["data"]:
					uuid = data["data"]["notification"].get("invoice_uuid")
				elif "notification" in data:
					uuid = data["notification"].get("invoice_uuid")
			elif endpoint == "customer_invoice":
				if "data" in data and "invoice" in data["data"]:
					uuid = data["data"]["invoice"].get("uuid")
				elif "invoice" in data:
					uuid = data["invoice"].get("uuid")
			elif endpoint == "legal_storage_receipt":
				if "data" in data:
					uuid = data["data"].get("object_id")
				else:
					uuid = data.get("object_id")

			# Solo testo: una lista arriverebbe a Frappe come operatore («like», «%») e l'avviso finirebbe sulla
			# prima transazione trovata, senza conoscerne l'UUID.
			if not uuid or not isinstance(uuid, str):
				frappe.throw(f"UUID non trovato nel webhook {endpoint}")

			# Trova la transazione per UUID
			transazioni = frappe.get_list(
				"Transazione SDI",
				filters={"uuid": uuid},
				fields=["name", "tipo_fattura", "fattura"],
			)

			if not transazioni:
				if endpoint == "legal_storage_receipt":
					# Le ricevute di conservazione arrivano anche per il ciclo passivo.
					fattura_passiva = frappe.db.get_value(
						"Fattura Fornitori SDI", {"uuid": uuid}, ["name", "company"], as_dict=True
					)
					if fattura_passiva:
						check_company(fattura_passiva.company)
						return register_legal_storage_on_supplier_invoice(
							fattura_passiva.name, data.get("data", data)
						)
				frappe.throw(f"Transazione SDI non trovata per UUID: {uuid}")

			# Ottieni la company dalla fattura collegata
			transazione = frappe.get_doc("Transazione SDI", transazioni[0]["name"])
			doc = frappe.get_doc(transazione.tipo_fattura, transazione.fattura)
			company = frappe.get_doc("Company", doc.company)

		elif endpoint == "supplier_invoice":
			# Per fatture fornitori, identifica la company dal cessionario
			from italian_invoice.providers.openapi_provider import OpenAPIProvider

			provider_temp = OpenAPIProvider()

			partita_iva_company = provider_temp._search_value_in_json(
				data, "cessionario_committente.dati_anagrafici.id_fiscale_iva.id_codice"
			)

			if not partita_iva_company or not isinstance(partita_iva_company, str):
				frappe.throw("Partita IVA company non trovata nel webhook")

			company_list = frappe.get_list("Company", filters={"tax_id": partita_iva_company})

			if not company_list:
				frappe.throw(f"Company non trovata con P.IVA: {partita_iva_company}")

			company = frappe.get_doc("Company", company_list[0]["name"])

		elif endpoint in ["invoice_status_quarantena", "invoice_status_invoice_error"]:
			# Per questi endpoint, prova a identificare la company
			# Se non riesci, logga e ritorna successo
			try:
				company = identify_company_from_webhook_data(data)
			except Exception:
				frappe.log_error(
					f"Impossibile identificare company per {endpoint}, webhook ignorato",
					"SDI Webhook Warning",
				)
				return {"success": True, "message": f"OK from {endpoint}"}

		else:
			frappe.throw(f"Endpoint webhook non riconosciuto: {endpoint}")

		check_company(company.name)

		# Ottieni provider configurato per la company
		provider = get_sdi_provider(company.name)

		# Delega al provider
		return provider.handle_webhook(endpoint, data)

	except Exception as e:
		frappe.log_error(f"Errore gestione webhook {endpoint}: {str(e)}", "SDI Webhook Error")
		raise


def get_xml(docname: str, doctype: str):
	# Una bozza può avere un nome provvisorio (BOZZA-…): non deve mai arrivare allo SDI.
	if frappe.db.get_value(doctype, docname, "docstatus") != 1:
		frappe.throw(_("Solo una fattura confermata può essere inviata al Sistema di Interscambio."))

	file_path = validate_invoice(docname, doctype)
	file_name = file_path.split("/")[-1]
	full_path = frappe.get_site_path("private", "files", file_name)

	with open(full_path, encoding="utf-8") as file:
		return file.read()

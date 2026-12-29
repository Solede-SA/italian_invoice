import frappe


@frappe.whitelist()
def get_default_bank_account(company: str):
	# «select» basta: chi compila un preventivo o una fattura può scegliere il conto senza poterlo aprire
	frappe.has_permission("Bank Account", "select", throw=True)
	lista = frappe.get_list(
		"Bank Account",
		filters={
			"company": company,
			"is_default": 1,
			"is_company_account": 1,
		},
		fields=["name"],
	)

	if len(lista) > 0:
		return lista[0]
	else:
		return None

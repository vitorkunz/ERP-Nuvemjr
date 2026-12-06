"""Extract financial snapshot (accounts, banks, journals, invoices, statements, reconciles, attachment metadata) from Odoo Online."""

import argparse
import json
import os
import sys

import requests

DEFAULT_ONLINE_URL = "https://financeiro-nuvem-jr.odoo.com"
DEFAULT_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staging")


class OdooOnlineClient:
    """Thin client for Odoo Online /json/2/ REST API."""

    def __init__(self, base_url, api_key):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Authorization": f"bearer {api_key}",
            "Content-Type": "application/json",
        }

    def call(self, model, method, body=None):
        resp = requests.post(
            f"{self.base_url}/json/2/{model}/{method}",
            headers=self.headers,
            json=body or {},
            timeout=60,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Odoo Online {model}.{method} HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.json()

    def fields_get(self, model):
        return self.call(model, "fields_get", {"attributes": ["type"]})

    def search_read(self, model, domain, fields):
        valid = set(self.fields_get(model).keys())
        req_fields = [f for f in fields if f in valid]
        return self.call(model, "search_read", {"domain": domain, "fields": req_fields})


def _m2o_id(val):
    if isinstance(val, dict):
        return val.get("id")
    if isinstance(val, (list, tuple)) and val:
        return val[0]
    if isinstance(val, int) and val > 0:
        return val
    return None


def _save_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)


def run_extract(args):
    api_key = (args.online_api_key or os.environ.get("ODOO_ONLINE_API_KEY", "")).strip()
    if not api_key:
        raise RuntimeError("Informe --online-api-key ou defina ODOO_ONLINE_API_KEY.")

    os.makedirs(args.staging_dir, exist_ok=True)
    online = OdooOnlineClient(args.online_url, api_key)

    # 1. Journals & Banks
    journals = online.search_read(
        "account.journal",
        [],
        ["id", "name", "code", "type", "bank_account_id", "default_account_id", "active"],
    )
    _save_json(os.path.join(args.staging_dir, "journals.json"), journals)

    try:
        res_banks = online.search_read("res.bank", [], ["id", "name", "bic"])
    except RuntimeError:
        res_banks = []
    partner_banks = online.search_read(
        "res.partner.bank",
        [],
        ["id", "display_name", "account_number", "acc_number", "bank_name", "bank_bic", "bank_id", "partner_id", "allow_out_payment"],
    )
    _save_json(
        os.path.join(args.staging_dir, "banks.json"),
        {"res_bank": res_banks, "res_partner_bank": partner_banks},
    )

    # 2. Invoices (all out_invoice, out_refund, in_invoice, in_refund - posted and drafts)
    inv_types = ["out_invoice", "out_refund", "in_invoice", "in_refund"]
    invoices = online.search_read(
        "account.move",
        [("move_type", "in", inv_types)],
        [
            "id",
            "name",
            "move_type",
            "state",
            "payment_state",
            "partner_id",
            "invoice_date",
            "invoice_date_due",
            "date",
            "journal_id",
            "ref",
            "payment_reference",
            "narration",
            "amount_untaxed",
            "amount_tax",
            "amount_total",
            "amount_residual",
            "l10n_latam_document_number",
            "l10n_latam_document_type_id",
            "invoice_line_ids",
        ],
    )
    inv_ids = [m["id"] for m in invoices]
    inv_lines = online.search_read(
        "account.move.line",
        [("move_id", "in", inv_ids)],
        [
            "id",
            "move_id",
            "sequence",
            "display_type",
            "product_id",
            "account_id",
            "partner_id",
            "name",
            "quantity",
            "price_unit",
            "discount",
            "debit",
            "credit",
            "balance",
            "date_maturity",
            "tax_ids",
        ],
    )
    lines_by_move = {}
    for ln in inv_lines:
        mid = _m2o_id(ln.get("move_id"))
        lines_by_move.setdefault(mid, []).append(ln)
    for m in invoices:
        m["lines"] = sorted(lines_by_move.get(m["id"], []), key=lambda x: (x.get("sequence", 10), x["id"]))

    _save_json(os.path.join(args.staging_dir, "invoices.json"), invoices)

    # 3. Statements & Statement Lines
    statements = online.search_read(
        "account.bank.statement",
        [],
        ["id", "name", "journal_id", "date", "balance_start", "balance_end_real"],
    )
    stmt_lines = online.search_read(
        "account.bank.statement.line",
        [],
        [
            "id",
            "date",
            "journal_id",
            "statement_id",
            "move_id",
            "partner_id",
            "payment_ref",
            "amount",
            "is_reconciled",
            "sequence",
        ],
    )
    st_move_ids = [_m2o_id(s.get("move_id")) for s in stmt_lines if _m2o_id(s.get("move_id"))]
    st_move_lines = online.search_read(
        "account.move.line",
        [("move_id", "in", st_move_ids)],
        [
            "id",
            "move_id",
            "account_id",
            "partner_id",
            "name",
            "debit",
            "credit",
            "balance",
            "date",
        ],
    )
    st_lines_by_move = {}
    for ln in st_move_lines:
        mid = _m2o_id(ln.get("move_id"))
        st_lines_by_move.setdefault(mid, []).append(ln)
    for s in stmt_lines:
        mid = _m2o_id(s.get("move_id"))
        s["move_lines"] = st_lines_by_move.get(mid, [])

    _save_json(
        os.path.join(args.staging_dir, "statements.json"),
        {"statements": statements, "statement_lines": stmt_lines},
    )

    # 4. Partial Reconciles + Accounts index
    reconciles = online.search_read(
        "account.partial.reconcile",
        [],
        ["id", "debit_move_id", "credit_move_id", "amount", "debit_amount_currency", "credit_amount_currency"],
    )
    rec_line_ids = sorted(
        {
            lid
            for r in reconciles
            for lid in (_m2o_id(r.get("debit_move_id")), _m2o_id(r.get("credit_move_id")))
            if lid
        }
    )
    rec_lines = online.search_read(
        "account.move.line",
        [("id", "in", rec_line_ids)],
        ["id", "move_id", "account_id", "partner_id", "name", "debit", "credit", "date"],
    )

    # Collect all used account IDs + 1.01.01.01.03
    all_acc_ids = sorted(
        {
            aid
            for ln in (inv_lines + st_move_lines + rec_lines)
            for aid in [_m2o_id(ln.get("account_id"))]
            if aid
        }
    )
    accounts = online.search_read(
        "account.account",
        ["|", ("id", "in", all_acc_ids), ("code", "=", "1.01.01.01.03")],
        ["id", "code", "name", "account_type", "reconcile"],
    )
    acc_by_id = {a["id"]: a for a in accounts}
    _save_json(os.path.join(args.staging_dir, "accounts.json"), accounts)

    move_lines_index = {}
    for ln in rec_lines:
        aid = _m2o_id(ln.get("account_id"))
        acc = acc_by_id.get(aid, {})
        move_lines_index[str(ln["id"])] = {
            "id": ln["id"],
            "move_id": _m2o_id(ln.get("move_id")),
            "account_id": aid,
            "account_code": acc.get("code", ""),
            "partner_id": _m2o_id(ln.get("partner_id")),
            "name": ln.get("name") or "",
            "debit": float(ln.get("debit") or 0.0),
            "credit": float(ln.get("credit") or 0.0),
            "date": ln.get("date"),
        }

    # Also compute per-account posted balances from Odoo Online for parity audit
    all_posted_lines = online.search_read(
        "account.move.line",
        [("parent_state", "=", "posted")],
        ["account_id", "debit", "credit"],
    )
    acc_balances = {}
    for ln in all_posted_lines:
        aid = _m2o_id(ln.get("account_id"))
        code = acc_by_id.get(aid, {}).get("code")
        if not code:
            continue
        acc_balances[code] = round(acc_balances.get(code, 0.0) + float(ln.get("debit") or 0.0) - float(ln.get("credit") or 0.0), 2)

    _save_json(
        os.path.join(args.staging_dir, "reconciles.json"),
        {
            "reconciles": reconciles,
            "move_lines_index": move_lines_index,
            "online_account_balances": acc_balances,
        },
    )

    # 5. Attachment metadata (no binary payloads)
    atts = online.search_read(
        "ir.attachment",
        [("res_model", "in", ["account.move", "account.payment", "account.bank.statement.line"])],
        ["id", "name", "mimetype", "file_size", "res_model", "res_id", "create_date"],
    )
    _save_json(os.path.join(args.staging_dir, "attachments_meta.json"), atts)

    print(
        f"[EXTRACT OK] accounts={len(accounts)} | banks={len(partner_banks)} | journals={len(journals)} | "
        f"invoices={len(invoices)} | statements={len(statements)} | stmt_lines={len(stmt_lines)} | "
        f"reconciles={len(reconciles)} | attachments_meta={len(atts)}"
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Extract financial snapshot from Odoo Online.")
    parser.add_argument("--online-url", default=DEFAULT_ONLINE_URL)
    parser.add_argument("--online-api-key", default="")
    parser.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    run_extract(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)

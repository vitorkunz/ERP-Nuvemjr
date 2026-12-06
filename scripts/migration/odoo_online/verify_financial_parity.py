"""Verify R$ 0,00 financial parity between Odoo Online staging snapshot and local Odoo 20."""

import argparse
import collections
import json
import os
import sys
import xmlrpc.client

DEFAULT_LOCAL_URL = "http://localhost:8069"
DEFAULT_LOCAL_DB = "nuvemjr-test"
DEFAULT_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staging")
OPENING_BANK_AMOUNT = 15443.11


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _m2o_id(val):
    if isinstance(val, dict):
        return val.get("id")
    if isinstance(val, (list, tuple)) and val:
        return val[0]
    if isinstance(val, int) and val > 0:
        return val
    return None


def main():
    parser = argparse.ArgumentParser(description="Verify financial parity between Odoo Online staging and local Odoo 20.")
    parser.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    parser.add_argument("--url", default=DEFAULT_LOCAL_URL)
    parser.add_argument("--db", default=DEFAULT_LOCAL_DB)
    parser.add_argument("--user", default="vitor.kunz@nuvemjr.com.br")
    parser.add_argument("--password", default="")
    args = parser.parse_args()

    password = (args.password or os.environ.get("ODOO_PASSWORD", "")).strip()
    if not password:
        raise RuntimeError("Informe --password ou defina ODOO_PASSWORD.")

    invoices_src = _load_json(os.path.join(args.staging_dir, "invoices.json"))
    statements_src = _load_json(os.path.join(args.staging_dir, "statements.json"))
    reconciles_src = _load_json(os.path.join(args.staging_dir, "reconciles.json"))
    manifest_path = os.path.join(args.staging_dir, "attachments_manifest.json")
    manifest = _load_json(manifest_path) if os.path.isfile(manifest_path) else []

    common = xmlrpc.client.ServerProxy(f"{args.url}/xmlrpc/2/common", allow_none=True)
    uid = common.authenticate(args.db, args.user, password, {})
    models = xmlrpc.client.ServerProxy(f"{args.url}/xmlrpc/2/object", allow_none=True)

    errors = []

    # 1. Invoice counts and totals by (move_type, state)
    inv_types = ["out_invoice", "out_refund", "in_invoice", "in_refund"]
    local_invs = models.execute_kw(
        args.db,
        uid,
        password,
        "account.move",
        "search_read",
        [[("move_type", "in", inv_types)]],
        {"fields": ["id", "move_type", "state", "payment_state", "amount_total"]},
    )

    src_groups = collections.defaultdict(lambda: [0, 0.0])
    for m in invoices_src:
        k = (m["move_type"], m["state"])
        src_groups[k][0] += 1
        src_groups[k][1] = round(src_groups[k][1] + float(m.get("amount_total") or 0.0), 2)

    loc_groups = collections.defaultdict(lambda: [0, 0.0])
    for m in local_invs:
        k = (m["move_type"], m["state"])
        loc_groups[k][0] += 1
        loc_groups[k][1] = round(loc_groups[k][1] + float(m.get("amount_total") or 0.0), 2)

    print("=== 1. Paridade de Faturas ===")
    for k in sorted(set(src_groups) | set(loc_groups)):
        sc, sa = src_groups[k]
        lc, la = loc_groups[k]
        diff = round(la - sa, 2)
        print(f"  {k[0]:12s} {k[1]:7s} | Online: {sc:3d} (R$ {sa:10,.2f}) | Local: {lc:3d} (R$ {la:10,.2f}) | Diff: {diff:.2f}")
        if sc != lc or abs(diff) > 0.01:
            errors.append(f"Divergencia em faturas {k}: Online=({sc}, {sa}) vs Local=({lc}, {la})")

    # 2. Statement lines
    src_st = statements_src.get("statement_lines") or []
    loc_st = models.execute_kw(
        args.db,
        uid,
        password,
        "account.bank.statement.line",
        "search_read",
        [[]],
        {"fields": ["id", "is_reconciled", "amount"]},
    )
    src_rec = sum(1 for s in src_st if s.get("is_reconciled"))
    loc_rec = sum(1 for s in loc_st if s.get("is_reconciled"))
    print(f"\n=== 2. Paridade de Extratos ===")
    print(f"  Online: {len(src_st)} linhas (reconciled={src_rec}, pending={len(src_st)-src_rec})")
    print(f"  Local : {len(loc_st)} linhas (reconciled={loc_rec}, pending={len(loc_st)-loc_rec})")
    if len(src_st) != len(loc_st) or src_rec != loc_rec:
        errors.append(f"Divergencia em extratos: Online=({len(src_st)}, rec={src_rec}) vs Local=({len(loc_st)}, rec={loc_rec})")

    # 3. Account balances
    online_bals = reconciles_src.get("online_account_balances") or {}
    local_accs = {
        a["id"]: a["code"]
        for a in models.execute_kw(args.db, uid, password, "account.account", "search_read", [[]], {"fields": ["id", "code"]})
    }
    local_lines = models.execute_kw(
        args.db,
        uid,
        password,
        "account.move.line",
        "search_read",
        [[("parent_state", "=", "posted")]],
        {"fields": ["account_id", "debit", "credit"]},
    )
    loc_bals = collections.defaultdict(float)
    for ln in local_lines:
        code = local_accs.get(_m2o_id(ln["account_id"]))
        if code:
            loc_bals[code] = round(loc_bals[code] + float(ln["debit"] or 0.0) - float(ln["credit"] or 0.0), 2)

    print("\n=== 3. Paridade de Saldos Contabeis (Contas Postadas) ===")
    for code in sorted(online_bals.keys()):
        ob = round(online_bals[code], 2)
        lb = round(loc_bals.get(code, 0.0), 2)
        expected_lb = round(ob + OPENING_BANK_AMOUNT, 2) if code == "1.01.01.02.03" else ob
        diff = round(lb - expected_lb, 2)
        note = " (incl. abertura +15,443.11)" if code == "1.01.01.02.03" else ""
        print(f"  {code:16s} | Online: {ob:11,.2f} | Local: {lb:11,.2f} | Diff: {diff:7.2f}{note}")
        if abs(diff) > 0.05:
            errors.append(f"Saldo divergente na conta {code}: esperado={expected_lb:.2f}, local={lb:.2f}")

    # 4. Attachments manifest
    mapped_atts = sum(1 for a in manifest if a.get("local_move_id"))
    print(f"\n=== 4. Manifesto de Anexos (p/ Google Drive) ===")
    print(f"  Total: {len(manifest)} | Vinculados a local_move_id: {mapped_atts}")

    if errors:
        print("\n[PARITY_FAIL]")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    print("\n[PARITY_OK] Divergencia = R$ 0,00. Saldo do Banco = R$ {:.2f}".format(loc_bals.get("1.01.01.02.03", 0.0)))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)

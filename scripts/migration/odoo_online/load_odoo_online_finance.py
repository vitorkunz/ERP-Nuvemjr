"""Idempotent loader of Accounts, Banks, Journals, Invoices, Statements and Reconciles from Odoo Online staging into Odoo 20."""

import argparse
import json
import os
import re
import sys
import unicodedata
import xmlrpc.client

DEFAULT_LOCAL_URL = "http://localhost:8069"
DEFAULT_LOCAL_DB = "nuvemjr-test"
DEFAULT_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staging")
EXT_MODULE = "nuvemjr_odoo_online"
IMPORT_CONTEXT = {
    "mail_create_nosubscribe": True,
    "mail_create_nolog": True,
    "tracking_disable": True,
    "mail_auto_subscribe_no_notify": True,
}
OPENING_BANK_AMOUNT = 15443.11
OPENING_BANK_DATE = "2025-12-31"
PARTNER_ALIASES = {
    "rafa locateli": "rafaela locateli",
    "nuvem jr": "nuvem jr",
}


def _norm_name(value):
    s = unicodedata.normalize("NFKD", (value or "").strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _m2o_id(val):
    if isinstance(val, dict):
        return val.get("id")
    if isinstance(val, (list, tuple)) and val:
        return val[0]
    if isinstance(val, int) and val > 0:
        return val
    return None


def _m2o_name(val):
    if isinstance(val, dict):
        return val.get("display_name") or val.get("name") or ""
    if isinstance(val, (list, tuple)) and len(val) > 1:
        return str(val[1])
    return ""


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


class OdooLocalRpc:
    """Thin XML-RPC wrapper for local Odoo 20 with xmlid cache."""

    def __init__(self, url, db, user, password):
        self.url = url.rstrip("/")
        self.db = db
        self.user = user
        self.password = password
        common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", allow_none=True)
        self.uid = common.authenticate(self.db, self.user, self.password, {})
        if not self.uid:
            raise RuntimeError(f"Falha na autenticacao XML-RPC em {self.url} (db={self.db}, user={self.user}).")
        self.models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", allow_none=True)
        self.xmlid_cache = {}
        self.valid_id_cache = {}
        for rec in self.search_read("ir.model.data", [("module", "=", EXT_MODULE)], ["name", "model", "res_id"]):
            self.xmlid_cache[rec["name"]] = (rec["model"], rec["res_id"])
        # Pre-validate migrated IDs in 1 RPC call per model
        for model_name in ("res.partner", "account.move", "account.bank.statement", "account.bank.statement.line", "res.partner.bank"):
            m_ids = [rid for (_, (mod, rid)) in self.xmlid_cache.items() if mod == model_name]
            if m_ids:
                existing_ids = set(self.execute(model_name, "search", [("id", "in", m_ids)]))
                for name, (mod, rid) in self.xmlid_cache.items():
                    if mod == model_name:
                        self.valid_id_cache[name] = rid if rid in existing_ids else None

    def execute(self, model, method, *args, **kwargs):
        return self.models.execute_kw(self.db, self.uid, self.password, model, method, list(args), kwargs)

    def search_read(self, model, domain, fields=None):
        kwargs = {"fields": fields} if fields else {}
        return self.execute(model, "search_read", domain, **kwargs)

    def register_xmlid(self, xmlid_name, model, res_id):
        self.valid_id_cache[xmlid_name] = res_id
        existing = self.xmlid_cache.get(xmlid_name)
        if existing and existing == (model, res_id):
            return
        stale = self.execute("ir.model.data", "search", [("module", "=", EXT_MODULE), ("name", "=", xmlid_name)])
        if stale:
            self.execute("ir.model.data", "unlink", stale)
        self.execute(
            "ir.model.data",
            "create",
            {
                "module": EXT_MODULE,
                "name": xmlid_name,
                "model": model,
                "res_id": res_id,
                "noupdate": True,
            },
        )
        self.xmlid_cache[xmlid_name] = (model, res_id)

    def find_valid_id(self, xmlid_name, model):
        if xmlid_name in self.valid_id_cache:
            cached_model, _ = self.xmlid_cache.get(xmlid_name, (None, None))
            if cached_model == model:
                return self.valid_id_cache[xmlid_name]
        cached_model, cached_id = self.xmlid_cache.get(xmlid_name, (None, None))
        if cached_model == model and cached_id:
            if self.execute(model, "search", [("id", "=", cached_id)]):
                self.valid_id_cache[xmlid_name] = cached_id
                return cached_id
        self.valid_id_cache[xmlid_name] = None
        return None


def _remove_demo_invoice(local, apply_changes):
    demos = local.search_read(
        "account.move",
        [("move_type", "=", "out_invoice"), ("state", "=", "draft"), ("amount_total", "=", 1344.0)],
        ["id", "name"],
    )
    removed = 0
    for d in demos:
        # Ensure it's not one of our migrated invoices
        is_migrated = any(
            mod_model == "account.move" and mod_id == d["id"]
            for mod_model, mod_id in local.xmlid_cache.values()
        )
        if not is_migrated:
            if apply_changes:
                local.execute("account.move", "unlink", [d["id"]])
            removed += 1
    return removed


def _update_dre_kpi(local, apply_changes):
    rows = local.search_read(
        "ir.model.data",
        [("module", "=", "nuvemjr_marketing_agency"), ("name", "=", "mis_kpi_desp_operacionais")],
        ["res_id"],
    )
    if not rows:
        return False
    kpi_id = rows[0]["res_id"]
    target_expr = "-balp[3.01.01.07%] - balp[3.11.01.07%] - balp[3.01.01.09%]"
    if apply_changes:
        local.execute("mis.report.kpi", "write", [kpi_id], {"expression": target_expr})
    return True


def _ensure_accounts_journals_banks(local, accounts_src, banks_src, apply_changes):
    # Accounts map by code
    local_accs = {
        a["code"]: a["id"]
        for a in local.search_read("account.account", [], ["id", "code"])
        if a.get("code")
    }
    created_acc = 0
    for a in accounts_src:
        code = a.get("code")
        if code and code not in local_accs:
            if apply_changes:
                new_id = local.execute(
                    "account.account",
                    "create",
                    {
                        "code": code,
                        "name": a.get("name") or code,
                        "account_type": a.get("account_type") or "asset_cash",
                        "reconcile": bool(a.get("reconcile")),
                    },
                    context=IMPORT_CONTEXT,
                )
                local_accs[code] = new_id
            created_acc += 1

    # Journals map
    journals_local = local.search_read("account.journal", [], ["id", "code", "type", "name", "bank_account_id"])
    journal_by_code = {j["code"]: j for j in journals_local if j.get("code")}
    journal_by_type = {}
    for j in journals_local:
        journal_by_type.setdefault(j["type"], j)

    # Ensure CSH1 Doacoes journal
    created_journals = 0
    if "CSH1" not in journal_by_code:
        if apply_changes:
            jid = local.execute(
                "account.journal",
                "create",
                {
                    "name": "Doações",
                    "code": "CSH1",
                    "type": "cash",
                    "default_account_id": local_accs.get("1.01.01.01.03"),
                },
                context=IMPORT_CONTEXT,
            )
            local.register_xmlid("journal_16", "account.journal", jid)
            journal_by_code["CSH1"] = {"id": jid, "code": "CSH1", "type": "cash"}
        created_journals += 1

    # Ensure res.partner.bank (Odoo 20 stores bank_name / bank_bic directly on res.partner.bank)
    pb_fields = set(local.execute("res.partner.bank", "fields_get", [], {"attributes": ["type"]}).keys())
    acc_field = "acc_number" if "acc_number" in pb_fields else "account_number"
    local_pbanks = {
        (pb.get(acc_field) or "").strip(): pb["id"]
        for pb in local.search_read("res.partner.bank", [], ["id", acc_field])
        if pb.get(acc_field)
    }

    created_pbanks = 0
    company_pbank_id = None
    for pb in banks_src.get("res_partner_bank") or []:
        acc_num = (pb.get("account_number") or pb.get("acc_number") or "").strip()
        if not acc_num:
            continue
        opid = _m2o_id(pb.get("partner_id"))
        if opid == 1:
            local_pid = 1
        else:
            local_pid = local.find_valid_id(f"partner_{opid}", "res.partner")
        if not local_pid:
            continue

        pbank_id = local_pbanks.get(acc_num)
        if not pbank_id:
            if apply_changes:
                vals = {acc_field: acc_num, "partner_id": local_pid}
                bname = (pb.get("bank_name") or "").strip()
                if not bname and " - " in (pb.get("display_name") or ""):
                    bname = pb["display_name"].split(" - ", 1)[1].strip()
                if bname and "bank_name" in pb_fields:
                    vals["bank_name"] = bname
                if pb.get("bank_bic") and "bank_bic" in pb_fields:
                    vals["bank_bic"] = pb["bank_bic"]
                if pb.get("allow_out_payment") is not None and "allow_out_payment" in pb_fields:
                    vals["allow_out_payment"] = bool(pb["allow_out_payment"])
                pbank_id = local.execute("res.partner.bank", "create", vals, context=IMPORT_CONTEXT)
                local.register_xmlid(f"partner_bank_{pb['id']}", "res.partner.bank", pbank_id)
                local_pbanks[acc_num] = pbank_id
            created_pbanks += 1
        if opid == 1 and pbank_id:
            company_pbank_id = pbank_id

    bank_journal = journal_by_code.get("BNK1") or journal_by_type.get("bank")
    if apply_changes and bank_journal and company_pbank_id and not bank_journal.get("bank_account_id"):
        local.execute("account.journal", "write", [bank_journal["id"]], {"bank_account_id": company_pbank_id})

    return {
        "accounts_by_code": local_accs,
        "journals_by_code": journal_by_code,
        "journals_by_type": journal_by_type,
        "created_acc": created_acc,
        "created_journals": created_journals,
        "created_pbanks": created_pbanks,
    }


def _ensure_opening_entry(local, infra, apply_changes):
    existing = local.find_valid_id("opening_bank_2025", "account.move")
    if existing:
        return existing, False

    accs = infra["accounts_by_code"]
    bank_acc_id = accs["1.01.01.02.03"]
    unaffected = local.search_read("account.account", [("account_type", "=", "equity_unaffected")], ["id", "code"])
    equity_acc_id = unaffected[0]["id"] if unaffected else accs.get("2.03.02.01.99")
    if not equity_acc_id:
        equity_rows = local.search_read("account.account", [("account_type", "=", "equity")], ["id"])
        equity_acc_id = equity_rows[0]["id"]

    misc_journal = infra["journals_by_code"].get("DIVERSOS") or infra["journals_by_code"].get("MISC") or infra["journals_by_type"].get("general")
    if not apply_changes:
        return None, True

    move_id = local.execute(
        "account.move",
        "create",
        {
            "move_type": "entry",
            "journal_id": misc_journal["id"],
            "date": OPENING_BANK_DATE,
            "ref": "Saldo Inicial Banco - Migração Odoo Online",
            "line_ids": [
                (
                    0,
                    0,
                    {
                        "account_id": bank_acc_id,
                        "name": "Saldo Inicial Banco (2025-12-31)",
                        "debit": OPENING_BANK_AMOUNT,
                        "credit": 0.0,
                    },
                ),
                (
                    0,
                    0,
                    {
                        "account_id": equity_acc_id,
                        "name": "Contrapartida Saldo Inicial Banco",
                        "debit": 0.0,
                        "credit": OPENING_BANK_AMOUNT,
                    },
                ),
            ],
        },
        context=IMPORT_CONTEXT,
    )
    local.execute("account.move", "action_post", [move_id], context=IMPORT_CONTEXT)
    local.register_xmlid("opening_bank_2025", "account.move", move_id)
    return move_id, True


def _build_local_partner_norm_map(local):
    norm_map = {}
    for p in local.search_read("res.partner", [], ["id", "name"]):
        key = _norm_name(p.get("name"))
        if key and key not in norm_map:
            norm_map[key] = p["id"]
    return norm_map


def _resolve_partner_id(local, opid, oname, norm_map):
    if not opid:
        return False
    if opid == 1:
        return 1
    pid = local.find_valid_id(f"partner_{opid}", "res.partner")
    if pid:
        return pid
    key = _norm_name(oname)
    key = PARTNER_ALIASES.get(key, key)
    if key and key in norm_map:
        return norm_map[key]
    return False


def _sync_invoices(local, infra, invoices_src, acc_id_to_code, partner_norm_map, apply_changes, stats):
    accs = infra["accounts_by_code"]
    sale_journal = infra["journals_by_code"].get("FAT") or infra["journals_by_type"].get("sale")
    purch_journal = infra["journals_by_code"].get("CONTA") or infra["journals_by_type"].get("purchase")

    online_prod_by_name = {
        p["name"].strip().lower(): p["id"]
        for p in local.search_read("product.product", [("active", "=", True)], ["id", "name"])
        if p.get("name")
    }
    doc_types = local.search_read("l10n_latam.document.type", [("country_id.code", "=", "BR")], ["id", "code", "name"])
    doc_type_by_code = {d["code"]: d["id"] for d in doc_types if d.get("code")}

    # Remove any orphan draft invoice left over from an interrupted run (not in xmlid_cache)
    migrated_move_ids = {
        res_id for (_, (mod, res_id)) in local.xmlid_cache.items() if mod == "account.move"
    }
    orphan_drafts = local.search_read(
        "account.move",
        [("move_type", "in", ["out_invoice", "out_refund", "in_invoice", "in_refund"]), ("state", "=", "draft")],
        ["id"],
    )
    orphan_ids = [d["id"] for d in orphan_drafts if d["id"] not in migrated_move_ids]
    if apply_changes and orphan_ids:
        local.execute("account.move", "unlink", orphan_ids)

    online_to_local_move = {}
    new_items = []
    seen_doc_nums = set()
    for em in local.search_read("account.move", [("id", "in", list(migrated_move_ids)), ("state", "=", "posted")], ["journal_id", "l10n_latam_document_number"]):
        if em.get("l10n_latam_document_number"):
            seen_doc_nums.add((_m2o_id(em["journal_id"]), em["l10n_latam_document_number"]))

    for inv in sorted(invoices_src, key=lambda x: (x.get("date") or "", x["id"])):
        xmlid = f"move_{inv['id']}"
        existing_id = local.find_valid_id(xmlid, "account.move")
        if existing_id:
            online_to_local_move[inv["id"]] = existing_id
            stats["invoices_existing"] += 1
            continue

        mtype = inv["move_type"]
        journal = sale_journal if mtype.startswith("out_") else purch_journal
        opid = _m2o_id(inv.get("partner_id"))
        partner_id = _resolve_partner_id(local, opid, _m2o_name(inv.get("partner_id")), partner_norm_map)

        line_cmds = []
        for ln in inv.get("lines") or []:
            dtype = ln.get("display_type")
            if dtype in ("payment_term", "tax"):
                continue
            if dtype in ("line_section", "line_note"):
                line_cmds.append((0, 0, {"display_type": dtype, "name": ln.get("name") or "-"}))
                continue

            o_acc_id = _m2o_id(ln.get("account_id"))
            acc_code = acc_id_to_code.get(o_acc_id)
            local_acc_id = accs.get(acc_code) if acc_code else None
            if not local_acc_id:
                continue

            lvals = {
                "display_type": "product",
                "name": ln.get("name") or "-",
                "account_id": local_acc_id,
                "quantity": float(ln.get("quantity") if ln.get("quantity") is not None else 1.0),
                "price_unit": float(ln.get("price_unit") or 0.0),
                "discount": float(ln.get("discount") or 0.0),
                "tax_ids": [(5, 0, 0)],
            }
            oprod_name = _m2o_name(ln.get("product_id"))
            if oprod_name:
                clean_pname = oprod_name.split("] ", 1)[-1].strip().lower()
                if clean_pname in online_prod_by_name:
                    lvals["product_id"] = online_prod_by_name[clean_pname]
            line_cmds.append((0, 0, lvals))

        vals = {
            "move_type": mtype,
            "journal_id": journal["id"],
            "date": inv.get("date") or inv.get("invoice_date"),
            "invoice_line_ids": line_cmds,
        }
        if partner_id:
            vals["partner_id"] = partner_id
        if inv.get("invoice_date"):
            vals["invoice_date"] = inv["invoice_date"]
        if inv.get("invoice_date_due"):
            vals["invoice_date_due"] = inv["invoice_date_due"]
        if inv.get("ref"):
            vals["ref"] = inv["ref"]
        if inv.get("payment_reference"):
            vals["payment_reference"] = inv["payment_reference"]
        if inv.get("narration"):
            vals["narration"] = inv["narration"]

        dt_name = _m2o_name(inv.get("l10n_latam_document_type_id"))
        if dt_name.startswith("(") and ")" in dt_name:
            dt_code = dt_name[1 : dt_name.index(")")].strip()
            if dt_code in doc_type_by_code:
                vals["l10n_latam_document_type_id"] = doc_type_by_code[dt_code]
        doc_num = inv.get("l10n_latam_document_number")
        if not doc_num and mtype.startswith("in_") and inv.get("state") == "posted":
            doc_num = inv.get("ref") or f"DOC-{inv['id']}"
        if doc_num:
            base_doc = doc_num
            suffix = 2
            while (journal["id"], doc_num) in seen_doc_nums:
                doc_num = f"{base_doc} ({suffix})"
                suffix += 1
            if inv.get("state") == "posted":
                seen_doc_nums.add((journal["id"], doc_num))
            vals["l10n_latam_document_number"] = doc_num

        if apply_changes:
            new_items.append((inv["id"], xmlid, vals, inv.get("state") == "posted"))
        else:
            stats["invoices_created"] += 1

    if apply_changes and new_items:
        batch_size = 25
        for start in range(0, len(new_items), batch_size):
            chunk = new_items[start : start + batch_size]
            created_ids = []
            try:
                created_ids = local.execute(
                    "account.move",
                    "create",
                    [item[2] for item in chunk],
                    context=IMPORT_CONTEXT,
                )
                to_post = [mid for item, mid in zip(chunk, created_ids) if item[3]]
                if to_post:
                    local.execute("account.move", "action_post", to_post, context=IMPORT_CONTEXT)
                imd_vals = []
                for (oid, xmlid, _, _), local_mid in zip(chunk, created_ids):
                    online_to_local_move[oid] = local_mid
                    local.xmlid_cache[xmlid] = ("account.move", local_mid)
                    local.valid_id_cache[xmlid] = local_mid
                    imd_vals.append(
                        {
                            "module": EXT_MODULE,
                            "name": xmlid,
                            "model": "account.move",
                            "res_id": local_mid,
                            "noupdate": True,
                        }
                    )
                    stats["invoices_created"] += 1
                local.execute("ir.model.data", "create", imd_vals)
            except xmlrpc.client.Fault:
                if created_ids:
                    try:
                        local.execute("account.move", "unlink", created_ids)
                    except xmlrpc.client.Fault:
                        pass
                # Fallback item-by-item to pinpoint any bad record
                for oid, xmlid, vals, is_posted in chunk:
                    local_mid = local.execute("account.move", "create", vals, context=IMPORT_CONTEXT)
                    if is_posted:
                        local.execute("account.move", "action_post", [local_mid], context=IMPORT_CONTEXT)
                    local.register_xmlid(xmlid, "account.move", local_mid)
                    online_to_local_move[oid] = local_mid
                    stats["invoices_created"] += 1

    return online_to_local_move


def _sync_statements(local, infra, statements_src, acc_id_to_code, partner_norm_map, online_to_local_move, apply_changes, stats):
    accs = infra["accounts_by_code"]
    bank_journal = infra["journals_by_code"].get("BNK1") or infra["journals_by_type"].get("bank")
    suspense_acc_id = accs.get("1.01.01.02.00")

    # 1. Statements
    online_to_local_stmt = {}
    for st in sorted(statements_src.get("statements") or [], key=lambda x: (x.get("date") or "", x["id"])):
        xmlid = f"statement_{st['id']}"
        existing_id = local.find_valid_id(xmlid, "account.bank.statement")
        if existing_id:
            online_to_local_stmt[st["id"]] = existing_id
            stats["statements_existing"] += 1
            continue
        vals = {
            "name": st.get("name") or f"BNK1 Extrato {st.get('date')}",
            "journal_id": bank_journal["id"],
            "date": st.get("date"),
            "balance_start": float(st.get("balance_start") or 0.0),
            "balance_end_real": float(st.get("balance_end_real") or 0.0),
        }
        if apply_changes:
            sid = local.execute("account.bank.statement", "create", vals, context=IMPORT_CONTEXT)
            local.register_xmlid(xmlid, "account.bank.statement", sid)
            online_to_local_stmt[st["id"]] = sid
        stats["statements_created"] += 1

    # 2. Statement Lines in batches of 50
    new_lines = []
    existing_to_fix = []
    for sl in sorted(statements_src.get("statement_lines") or [], key=lambda x: (x.get("date") or "", x["id"])):
        xmlid = f"stmt_line_{sl['id']}"
        o_move_id = _m2o_id(sl.get("move_id"))
        opid = _m2o_id(sl.get("partner_id"))
        partner_id = _resolve_partner_id(local, opid, _m2o_name(sl.get("partner_id")), partner_norm_map)
        counterpart_lines = [
            ml
            for ml in (sl.get("move_lines") or [])
            if acc_id_to_code.get(_m2o_id(ml.get("account_id"))) != "1.01.01.02.03"
        ]
        has_real_counterpart = any(
            acc_id_to_code.get(_m2o_id(ml.get("account_id"))) not in ("1.01.01.02.03", "1.01.01.02.00")
            for ml in (sl.get("move_lines") or [])
        )

        existing_sl_id = local.find_valid_id(xmlid, "account.bank.statement.line")
        if existing_sl_id:
            if o_move_id:
                existing_mid = local.find_valid_id(f"move_{o_move_id}", "account.move")
                if existing_mid:
                    online_to_local_move[o_move_id] = existing_mid
                    if has_real_counterpart:
                        existing_to_fix.append((existing_mid, sl, partner_id, counterpart_lines))
            stats["stmt_lines_existing"] += 1
            continue

        ost_id = _m2o_id(sl.get("statement_id"))

        vals = {
            "journal_id": bank_journal["id"],
            "date": sl.get("date"),
            "payment_ref": sl.get("payment_ref") or "-",
            "amount": float(sl.get("amount") or 0.0),
            "sequence": int(sl.get("sequence") or 1),
        }
        if partner_id:
            vals["partner_id"] = partner_id
        if ost_id and ost_id in online_to_local_stmt:
            vals["statement_id"] = online_to_local_stmt[ost_id]

        if not apply_changes:
            stats["stmt_lines_created"] += 1
            continue

        new_lines.append((sl, xmlid, o_move_id, partner_id, vals))

    def apply_counterpart_lines(items):
        if not items:
            return
        rec_mids = [item[0] for item in items]
        all_lines = local.search_read(
            "account.move.line",
            [("move_id", "in", rec_mids)],
            ["id", "move_id", "account_id"],
        )
        susp_by_move = {}
        non_bank_accs_by_move = {}
        bank_acc_id = accs.get("1.01.01.02.03")
        for r in all_lines:
            mid = _m2o_id(r["move_id"])
            aid = _m2o_id(r["account_id"])
            if aid == suspense_acc_id:
                susp_by_move.setdefault(mid, []).append(r["id"])
            if aid != bank_acc_id:
                non_bank_accs_by_move.setdefault(mid, set()).add(aid)

        # Only modify moves that currently only have Bank Suspense on the counterpart side
        filtered = [
            item
            for item in items
            if susp_by_move.get(item[0]) and non_bank_accs_by_move.get(item[0]) == {suspense_acc_id}
        ]
        if not filtered:
            return

        filt_mids = [item[0] for item in filtered]
        local.execute("account.move", "button_draft", filt_mids, context=IMPORT_CONTEXT)
        post_mids = []
        for local_mid, sl, partner_id, counterpart_lines in filtered:
            suspense_ids = susp_by_move.get(local_mid, [])
            line_cmds = [(2, sid, 0) for sid in suspense_ids]
            for cl in counterpart_lines:
                c_code = acc_id_to_code.get(_m2o_id(cl.get("account_id")))
                c_acc_id = accs.get(c_code)
                if not c_acc_id:
                    continue
                cl_opid = _m2o_id(cl.get("partner_id"))
                cl_pid = _resolve_partner_id(local, cl_opid, _m2o_name(cl.get("partner_id")), partner_norm_map) or partner_id
                cl_vals = {
                    "account_id": c_acc_id,
                    "name": cl.get("name") or sl.get("payment_ref") or "-",
                    "debit": float(cl.get("debit") or 0.0),
                    "credit": float(cl.get("credit") or 0.0),
                }
                if cl_pid:
                    cl_vals["partner_id"] = cl_pid
                line_cmds.append((0, 0, cl_vals))
            local.execute("account.move", "write", [local_mid], {"line_ids": line_cmds}, context=IMPORT_CONTEXT)
            post_mids.append(local_mid)
        if post_mids:
            local.execute("account.move", "action_post", post_mids, context=IMPORT_CONTEXT)

    if apply_changes and existing_to_fix:
        for start in range(0, len(existing_to_fix), 50):
            apply_counterpart_lines(existing_to_fix[start : start + 50])

    if apply_changes and new_lines:
        batch_size = 50
        for start in range(0, len(new_lines), batch_size):
            chunk = new_lines[start : start + batch_size]
            created_sl_ids = local.execute(
                "account.bank.statement.line",
                "create",
                [item[4] for item in chunk],
                context=IMPORT_CONTEXT,
            )
            sl_rows = {
                r["id"]: _m2o_id(r.get("move_id"))
                for r in local.search_read("account.bank.statement.line", [("id", "in", created_sl_ids)], ["id", "move_id"])
            }
            imd_vals = []
            to_reconcile_moves = []
            for (sl, xmlid, o_move_id, partner_id, _), local_sl_id in zip(chunk, created_sl_ids):
                stats["stmt_lines_created"] += 1
                local.xmlid_cache[xmlid] = ("account.bank.statement.line", local_sl_id)
                local.valid_id_cache[xmlid] = local_sl_id
                imd_vals.append(
                    {
                        "module": EXT_MODULE,
                        "name": xmlid,
                        "model": "account.bank.statement.line",
                        "res_id": local_sl_id,
                        "noupdate": True,
                    }
                )
                local_mid = sl_rows.get(local_sl_id)
                if local_mid and o_move_id:
                    m_xmlid = f"move_{o_move_id}"
                    online_to_local_move[o_move_id] = local_mid
                    local.xmlid_cache[m_xmlid] = ("account.move", local_mid)
                    local.valid_id_cache[m_xmlid] = local_mid
                    imd_vals.append(
                        {
                            "module": EXT_MODULE,
                            "name": m_xmlid,
                            "model": "account.move",
                            "res_id": local_mid,
                            "noupdate": True,
                        }
                    )
                has_real = any(
                    acc_id_to_code.get(_m2o_id(ml.get("account_id"))) not in ("1.01.01.02.03", "1.01.01.02.00")
                    for ml in (sl.get("move_lines") or [])
                )
                if has_real and local_mid:
                    counterpart_lines = [
                        ml
                        for ml in (sl.get("move_lines") or [])
                        if acc_id_to_code.get(_m2o_id(ml.get("account_id"))) != "1.01.01.02.03"
                    ]
                    if counterpart_lines:
                        to_reconcile_moves.append((local_mid, sl, partner_id, counterpart_lines))

            if imd_vals:
                local.execute("ir.model.data", "create", imd_vals)

            apply_counterpart_lines(to_reconcile_moves)


def _sync_reconciles(local, reconciles_src, online_to_local_move, apply_changes, stats):
    reconciles = reconciles_src.get("reconciles") or []
    idx = reconciles_src.get("move_lines_index") or {}

    if not apply_changes:
        stats["reconciles_planned"] = len(reconciles)
        return

    # Fetch all local move lines on reconcilable accounts across migrated moves
    local_move_ids = sorted(set(online_to_local_move.values()))
    if not local_move_ids:
        return

    local_accs = {a["id"]: a["code"] for a in local.search_read("account.account", [("reconcile", "=", True)], ["id", "code"])}
    rec_acc_ids = sorted(local_accs.keys())
    local_lines = local.search_read(
        "account.move.line",
        [("move_id", "in", local_move_ids), ("account_id", "in", rec_acc_ids), ("parent_state", "=", "posted")],
        ["id", "move_id", "account_id", "debit", "credit", "amount_residual", "reconciled"],
    )
    by_move_acc = {}
    for ln in local_lines:
        mid = _m2o_id(ln["move_id"])
        code = local_accs.get(_m2o_id(ln["account_id"]), "")
        by_move_acc.setdefault((mid, code), []).append(ln)

    def pick_local_line(online_line_meta, is_debit):
        omid = online_line_meta.get("move_id")
        lmid = online_to_local_move.get(omid)
        if not lmid:
            return None
        code = online_line_meta.get("account_code", "")
        candidates = by_move_acc.get((lmid, code), [])
        target_amt = float(online_line_meta.get("debit" if is_debit else "credit") or 0.0)
        # Prefer unreconciled line with matching side and closest amount
        best = None
        for ln in candidates:
            side_amt = float(ln["debit"] if is_debit else ln["credit"])
            if side_amt <= 0.0:
                continue
            if not ln.get("reconciled") and abs(side_amt - target_amt) < 0.02:
                return ln
            if best is None:
                best = ln
        return best

    for pr in reconciles:
        d_meta = idx.get(str(_m2o_id(pr.get("debit_move_id"))))
        c_meta = idx.get(str(_m2o_id(pr.get("credit_move_id"))))
        if not d_meta or not c_meta:
            stats["reconciles_skipped"] += 1
            continue
        d_ln = pick_local_line(d_meta, True)
        c_ln = pick_local_line(c_meta, False)
        if not d_ln or not c_ln:
            stats["reconciles_skipped"] += 1
            continue
        if d_ln.get("reconciled") and c_ln.get("reconciled"):
            stats["reconciles_already"] += 1
            continue
        try:
            local.execute("account.move.line", "reconcile", [d_ln["id"], c_ln["id"]], context=IMPORT_CONTEXT)
            stats["reconciles_applied"] += 1
        except xmlrpc.client.Fault as exc:
            if "cannot marshal None" in str(exc):
                stats["reconciles_applied"] += 1
            else:
                stats["reconciles_failed"] += 1
                print(f"[AVISO] Falha ao conciliar par {pr['id']} (d={d_ln['id']}, c={c_ln['id']}): {exc}")
                continue
        refreshed = local.search_read(
            "account.move.line",
            [("id", "in", [d_ln["id"], c_ln["id"]])],
            ["id", "reconciled", "amount_residual"],
        )
        rmap = {r["id"]: r for r in refreshed}
        if d_ln["id"] in rmap:
            d_ln["reconciled"] = rmap[d_ln["id"]]["reconciled"]
        if c_ln["id"] in rmap:
            c_ln["reconciled"] = rmap[c_ln["id"]]["reconciled"]


def _write_attachments_manifest(local, staging_dir, atts_meta, invoices_src, statements_src, online_to_local_move):
    move_info = {}
    for inv in invoices_src:
        move_info[inv["id"]] = {
            "move_name": inv.get("name"),
            "move_type": inv.get("move_type"),
            "date": inv.get("invoice_date") or inv.get("date"),
            "partner_name": _m2o_name(inv.get("partner_id")),
        }
    for sl in statements_src.get("statement_lines") or []:
        omid = _m2o_id(sl.get("move_id"))
        if omid:
            move_info[omid] = {
                "move_name": _m2o_name(sl.get("move_id")),
                "move_type": "statement_line",
                "date": sl.get("date"),
                "partner_name": _m2o_name(sl.get("partner_id")),
            }

    manifest = []
    for att in atts_meta:
        ores_id = att.get("res_id")
        local_mid = online_to_local_move.get(ores_id) if att.get("res_model") == "account.move" else None
        info = move_info.get(ores_id, {})
        manifest.append(
            {
                "online_attachment_id": att["id"],
                "name": att.get("name"),
                "mimetype": att.get("mimetype"),
                "file_size": att.get("file_size"),
                "res_model": att.get("res_model"),
                "online_res_id": ores_id,
                "local_move_id": local_mid,
                "move_name": info.get("move_name"),
                "move_type": info.get("move_type"),
                "date": info.get("date"),
                "partner_name": info.get("partner_name"),
            }
        )
    out_path = os.path.join(staging_dir, "attachments_manifest.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    return out_path, len(manifest)


def run_load(args):
    password = (args.password or os.environ.get("ODOO_PASSWORD", "")).strip()
    if not password:
        raise RuntimeError("Informe --password ou defina ODOO_PASSWORD.")

    accounts_src = _load_json(os.path.join(args.staging_dir, "accounts.json"))
    banks_src = _load_json(os.path.join(args.staging_dir, "banks.json"))
    invoices_src = _load_json(os.path.join(args.staging_dir, "invoices.json"))
    statements_src = _load_json(os.path.join(args.staging_dir, "statements.json"))
    reconciles_src = _load_json(os.path.join(args.staging_dir, "reconciles.json"))
    atts_meta = _load_json(os.path.join(args.staging_dir, "attachments_meta.json"))

    acc_id_to_code = {a["id"]: a["code"] for a in accounts_src if a.get("code")}

    local = OdooLocalRpc(args.url, args.db, args.user, password)

    stats = {
        "demo_invoices_removed": 0,
        "dre_kpi_updated": False,
        "accounts_created": 0,
        "journals_created": 0,
        "partner_banks_created": 0,
        "opening_entry_created": False,
        "invoices_created": 0,
        "invoices_existing": 0,
        "statements_created": 0,
        "statements_existing": 0,
        "stmt_lines_created": 0,
        "stmt_lines_existing": 0,
        "reconciles_planned": 0,
        "reconciles_applied": 0,
        "reconciles_already": 0,
        "reconciles_skipped": 0,
        "reconciles_failed": 0,
        "attachments_manifested": 0,
    }

    stats["demo_invoices_removed"] = _remove_demo_invoice(local, args.apply)
    stats["dre_kpi_updated"] = _update_dre_kpi(local, args.apply)

    infra = _ensure_accounts_journals_banks(local, accounts_src, banks_src, args.apply)
    stats["accounts_created"] = infra["created_acc"]
    stats["journals_created"] = infra["created_journals"]
    stats["partner_banks_created"] = infra["created_pbanks"]

    _, opening_created = _ensure_opening_entry(local, infra, args.apply)
    stats["opening_entry_created"] = opening_created
    if args.apply:
        print("[PROGRESSO] Contas, diarios, bancos e abertura concluidos.", flush=True)

    partner_norm_map = _build_local_partner_norm_map(local)

    online_to_local_move = _sync_invoices(local, infra, invoices_src, acc_id_to_code, partner_norm_map, args.apply, stats)
    if args.apply:
        print(f"[PROGRESSO] Faturas concluidas (+{stats['invoices_created']}/={stats['invoices_existing']}).", flush=True)
    _sync_statements(local, infra, statements_src, acc_id_to_code, partner_norm_map, online_to_local_move, args.apply, stats)
    if args.apply:
        print(f"[PROGRESSO] Extratos concluidos (+{stats['stmt_lines_created']}/={stats['stmt_lines_existing']}).", flush=True)
    _sync_reconciles(local, reconciles_src, online_to_local_move, args.apply, stats)
    if args.apply:
        print(f"[PROGRESSO] Conciliacoes concluidas (aplicadas={stats['reconciles_applied']}).", flush=True)

    if args.apply:
        _, manifest_count = _write_attachments_manifest(
            local, args.staging_dir, atts_meta, invoices_src, statements_src, online_to_local_move
        )
        stats["attachments_manifested"] = manifest_count
    else:
        stats["attachments_manifested"] = len(atts_meta)

    mode_label = "APPLY (gravado)" if args.apply else "DRY-RUN (simulacao sem gravar)"
    print(f"\n=== Resultado {mode_label} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")


def build_parser():
    parser = argparse.ArgumentParser(description="Load Odoo Online financial staging into local Odoo 20.")
    parser.add_argument("--staging-dir", default=DEFAULT_STAGING_DIR)
    parser.add_argument("--url", default=DEFAULT_LOCAL_URL)
    parser.add_argument("--db", default=DEFAULT_LOCAL_DB)
    parser.add_argument("--user", default="vitor.kunz@nuvemjr.com.br")
    parser.add_argument("--password", default="")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Simulate without writing (default).")
    mode.add_argument("--apply", action="store_true", help="Create/update records in local Odoo.")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    run_load(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)

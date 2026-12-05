"""Idempotent sync of Products, Customers and Vendors from Odoo Online (/json/2/) to Odoo 20."""

import argparse
import os
import re
import sys
import unicodedata
import xmlrpc.client

import requests

DEFAULT_ONLINE_URL = "https://financeiro-nuvem-jr.odoo.com"
DEFAULT_LOCAL_URL = "http://localhost:8069"
DEFAULT_LOCAL_DB = "nuvemjr-test"
EXT_MODULE = "nuvemjr_odoo_online"
SELF_COMPANY_VAT = "31316267000116"
IMPORT_CONTEXT = {
    "mail_create_nosubscribe": True,
    "mail_create_nolog": True,
    "tracking_disable": True,
    "mail_auto_subscribe_no_notify": True,
}


def _m2o_id(val):
    if isinstance(val, dict):
        return val.get("id")
    if isinstance(val, (list, tuple)) and val:
        return val[0]
    if isinstance(val, int) and val > 0:
        return val
    return None


def _clean_vat(vat):
    if not vat:
        return ""
    return re.sub(r"\D+", "", str(vat))


def _norm_city(name):
    raw = unicodedata.normalize("NFKD", (name or "").strip().lower())
    ascii_s = "".join(ch for ch in raw if not unicodedata.combining(ch))
    for ch in ("'", "`", "-", ".", ","):
        ascii_s = ascii_s.replace(ch, " ")
    return " ".join(ascii_s.split())


def _parse_street(street):
    raw = (street or "").strip()
    if not raw:
        return "", ""
    m = re.match(r"^(.*?),\s*(\d+[A-Za-z0-9/-]*|s/n|sn)\b(.*)$", raw, re.IGNORECASE)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return raw, ""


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

    def search_read(self, model, domain, fields):
        return self.call(model, "search_read", {"domain": domain, "fields": fields})


class OdooLocalRpc:
    """Thin XML-RPC wrapper for local Odoo 20."""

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
        for rec in self.search_read("ir.model.data", [("module", "=", EXT_MODULE)], ["name", "model", "res_id"]):
            self.xmlid_cache[rec["name"]] = (rec["model"], rec["res_id"])

    def execute(self, model, method, *args, **kwargs):
        return self.models.execute_kw(self.db, self.uid, self.password, model, method, list(args), kwargs)

    def search_read(self, model, domain, fields=None):
        kwargs = {"fields": fields} if fields else {}
        return self.execute(model, "search_read", domain, **kwargs)

    def register_xmlid(self, xmlid_name, model, res_id):
        existing = self.xmlid_cache.get(xmlid_name)
        if existing and existing == (model, res_id):
            return
        stale = self.execute(
            "ir.model.data",
            "search",
            [("module", "=", EXT_MODULE), ("name", "=", xmlid_name)],
        )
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


def _build_geo_maps(online, local):
    online_countries = {c["id"]: (c.get("code") or "").upper() for c in online.search_read("res.country", [], ["id", "code"])}
    local_countries = {(c.get("code") or "").upper(): c["id"] for c in local.search_read("res.country", [], ["id", "code"]) if c.get("code")}

    country_map = {}
    for oid, code in online_countries.items():
        if code and code in local_countries:
            country_map[oid] = local_countries[code]

    online_states = online.search_read("res.country.state", [], ["id", "code", "country_id"])
    local_states = {}
    for st in local.search_read("res.country.state", [], ["id", "code", "country_id"]):
        cid = _m2o_id(st.get("country_id"))
        code = (st.get("code") or "").upper()
        if cid and code:
            local_states[(cid, code)] = st["id"]

    state_map = {}
    for st in online_states:
        ocid = _m2o_id(st.get("country_id"))
        lcid = country_map.get(ocid)
        code = (st.get("code") or "").upper()
        if lcid and code and (lcid, code) in local_states:
            state_map[st["id"]] = local_states[(lcid, code)]

    br_country_id = local_countries.get("BR")
    local_cities = {}
    if br_country_id:
        for ct in local.search_read(
            "res.city",
            [("country_id", "=", br_country_id)],
            ["id", "name", "state_id"],
        ):
            sid = _m2o_id(ct.get("state_id"))
            nc = _norm_city(ct.get("name"))
            if not nc:
                continue
            if sid and (sid, nc) not in local_cities:
                local_cities[(sid, nc)] = ct["id"]
            if (None, nc) not in local_cities:
                local_cities[(None, nc)] = ct["id"]

    return country_map, state_map, local_cities, br_country_id


def run_sync(args):
    api_key = (args.online_api_key or os.environ.get("ODOO_ONLINE_API_KEY", "")).strip()
    if not api_key:
        raise RuntimeError("Informe --online-api-key ou defina ODOO_ONLINE_API_KEY.")

    password = (args.password or os.environ.get("ODOO_PASSWORD", "")).strip()
    if not password:
        raise RuntimeError("Informe --password ou defina ODOO_PASSWORD.")

    online = OdooOnlineClient(args.online_url, api_key)
    local = OdooLocalRpc(args.url, args.db, args.user, password)

    country_map, state_map, local_cities, br_country_id = _build_geo_maps(online, local)

    partner_fields_local = set(local.execute("res.partner", "fields_get", [], {"attributes": ["type"]}).keys())
    product_fields_local = set(local.execute("product.template", "fields_get", [], {"attributes": ["type"]}).keys())
    partner_fields_online = set(online.call("res.partner", "fields_get", {"attributes": ["type"]}).keys())
    product_fields_online = set(online.call("product.template", "fields_get", {"attributes": ["type"]}).keys())

    # 1. Fetch and filter Partners (Customers & Vendors, excluding internal users & Nuvem Jr. itself)
    online_partner_fields = [
        f
        for f in [
            "id",
            "name",
            "is_company",
            "parent_id",
            "type",
            "vat",
            "email",
            "phone",
            "street",
            "street2",
            "street_name",
            "street_number",
            "street_number2",
            "city",
            "zip",
            "state_id",
            "country_id",
            "l10n_br_ie_code",
            "l10n_br_im_code",
            "website",
            "comment",
            "function",
            "customer_rank",
            "supplier_rank",
            "user_ids",
        ]
        if f in partner_fields_online
    ]
    raw_partners = online.search_read("res.partner", [("active", "=", True)], online_partner_fields)
    partners_to_sync = []
    for p in raw_partners:
        if p.get("user_ids"):
            continue
        if p["id"] == 1 or _clean_vat(p.get("vat")) == SELF_COMPANY_VAT:
            continue
        partners_to_sync.append(p)

    # Index existing local non-user partners for deduplication
    local_partners = local.search_read(
        "res.partner",
        [("active", "=", True), ("user_ids", "=", False), ("id", "!=", 1)],
        ["id", "name", "vat"],
    )
    local_by_vat = {}
    local_by_name = {}
    for lp in local_partners:
        cv = _clean_vat(lp.get("vat"))
        if cv and cv not in local_by_vat:
            local_by_vat[cv] = lp["id"]
        nm = (lp.get("name") or "").strip().lower()
        if nm and nm not in local_by_name:
            local_by_name[nm] = lp["id"]

    stats = {
        "partners_total_source": len(partners_to_sync),
        "partners_created": 0,
        "partners_updated": 0,
        "partners_parents_linked": 0,
        "products_total_source": 0,
        "products_created": 0,
        "products_updated": 0,
    }

    online_to_local_partner = {}
    # Pass 1: create/update partners without parent_id
    for p in partners_to_sync:
        xmlid = f"partner_{p['id']}"
        cached_model, cached_id = local.xmlid_cache.get(xmlid, (None, None))
        target_id = None
        if cached_model == "res.partner" and cached_id:
            if local.execute("res.partner", "search", [("id", "=", cached_id)]):
                target_id = cached_id

        clean_vat = _clean_vat(p.get("vat"))
        if not target_id and clean_vat and clean_vat in local_by_vat:
            target_id = local_by_vat[clean_vat]
        if not target_id:
            nm_key = (p.get("name") or "").strip().lower()
            if nm_key and nm_key in local_by_name and _clean_vat(p.get("vat")) != SELF_COMPANY_VAT:
                target_id = local_by_name[nm_key]

        vals = {
            "name": (p.get("name") or "").strip(),
            "is_company": bool(p.get("is_company")),
            "type": p.get("type") or "contact",
        }
        for fname in (
            "vat",
            "email",
            "phone",
            "street",
            "street2",
            "city",
            "zip",
            "website",
            "comment",
            "function",
            "l10n_br_ie_code",
            "l10n_br_im_code",
        ):
            if fname in partner_fields_local and p.get(fname):
                vals[fname] = p[fname]
        if "customer_rank" in partner_fields_local and p.get("customer_rank") is not None:
            vals["customer_rank"] = int(p["customer_rank"])
        if "supplier_rank" in partner_fields_local and p.get("supplier_rank") is not None:
            vals["supplier_rank"] = int(p["supplier_rank"])

        ocid = _m2o_id(p.get("country_id"))
        if ocid and ocid in country_map:
            vals["country_id"] = country_map[ocid]
        osid = _m2o_id(p.get("state_id"))
        if osid and osid in state_map:
            vals["state_id"] = state_map[osid]

        is_br = (br_country_id and vals.get("country_id") == br_country_id) or (
            len(clean_vat) in (11, 14) and not vals.get("country_id")
        )
        if is_br:
            if br_country_id and not vals.get("country_id"):
                vals["country_id"] = br_country_id
            if "street_name" in partner_fields_local:
                st_name = (p.get("street_name") or "").strip()
                st_num = (p.get("street_number") or "").strip()
                if not st_name and p.get("street"):
                    st_name, parsed_num = _parse_street(p.get("street"))
                    if not st_num:
                        st_num = parsed_num
                if st_name:
                    vals["street_name"] = st_name
                if st_num and "street_number" in partner_fields_local:
                    vals["street_number"] = st_num
            if "district" in partner_fields_local and p.get("street2"):
                vals["district"] = str(p["street2"]).strip()[:32]
                if p.get("street_number2"):
                    vals["street2"] = str(p["street_number2"]).strip()
                else:
                    vals.pop("street2", None)
            elif p.get("street_number2"):
                vals["street2"] = str(p["street_number2"]).strip()
            if "city_id" in partner_fields_local and p.get("city"):
                nc = _norm_city(p.get("city"))
                cid_match = local_cities.get((vals.get("state_id"), nc)) or local_cities.get((None, nc))
                if cid_match:
                    vals["city_id"] = cid_match
            if vals.get("is_company") and "legal_name" in partner_fields_local and not vals.get("legal_name"):
                vals["legal_name"] = vals["name"]

        def _save_partner(p_vals):
            nonlocal target_id
            if target_id:
                local.execute("res.partner", "write", [target_id], p_vals, context=IMPORT_CONTEXT)
                local.register_xmlid(xmlid, "res.partner", target_id)
                stats["partners_updated"] += 1
            else:
                target_id = local.execute("res.partner", "create", p_vals, context=IMPORT_CONTEXT)
                local.register_xmlid(xmlid, "res.partner", target_id)
                stats["partners_created"] += 1

        if args.apply:
            try:
                _save_partner(vals)
            except xmlrpc.client.Fault as exc:
                err_low = str(exc).lower()
                is_ie_err = any(k in err_low for k in ("inscri", "state tax number", "l10n_br_ie_code"))
                is_vat_err = any(k in err_low for k in ("cpf", "cnpj", "vat", "already a partner", "duplic"))
                if not is_ie_err and not is_vat_err:
                    raise

                if is_ie_err and "l10n_br_ie_code" in vals:
                    bad_ie = vals.pop("l10n_br_ie_code")
                    prev_comment = vals.get("comment") or ""
                    vals["comment"] = f"{prev_comment}\n[IE pendente de revisao do Odoo Online: {bad_ie}]".strip()
                    print(f"[AVISO] IE invalida ignorada (salva em notas) para '{vals['name']}': {bad_ie}")
                    try:
                        _save_partner(vals)
                        err_low = ""
                    except xmlrpc.client.Fault as exc2:
                        err_low = str(exc2).lower()
                        is_vat_err = any(k in err_low for k in ("cpf", "cnpj", "vat", "already a partner", "duplic"))
                        if not is_vat_err:
                            raise

                if err_low:
                    raw_vat = vals.pop("vat", None)
                    fixed_vat = None
                    if raw_vat and "already a partner" not in err_low and "duplic" not in err_low:
                        digits = _clean_vat(raw_vat)
                        if len(digits) == 13:
                            fixed_vat = digits.zfill(14)
                        elif len(digits) == 10:
                            fixed_vat = digits.zfill(11)
                    if fixed_vat:
                        try:
                            vals["vat"] = fixed_vat
                            _save_partner(vals)
                            print(f"[AVISO] VAT corrigido com zero a esquerda para '{vals['name']}': {raw_vat} -> {fixed_vat}")
                            raw_vat = None
                        except xmlrpc.client.Fault:
                            vals.pop("vat", None)
                    if raw_vat is not None:
                        prev_comment = vals.get("comment") or ""
                        vals["comment"] = f"{prev_comment}\n[CNPJ/CPF pendente de revisao do Odoo Online: {raw_vat}]".strip()
                        _save_partner(vals)
                        print(f"[AVISO] VAT invalido/duplicado ignorado (salvo em notas) para '{vals['name']}': {raw_vat}")
            online_to_local_partner[p["id"]] = target_id
            if clean_vat:
                local_by_vat[clean_vat] = target_id
            local_by_name[vals["name"].lower()] = target_id
        else:
            stats["partners_updated" if target_id else "partners_created"] += 1
            if target_id:
                online_to_local_partner[p["id"]] = target_id

    # Pass 2: link parent_id for child contacts
    for p in partners_to_sync:
        oparent = _m2o_id(p.get("parent_id"))
        if oparent and p["id"] in online_to_local_partner and oparent in online_to_local_partner:
            child_id = online_to_local_partner[p["id"]]
            parent_id = online_to_local_partner[oparent]
            if child_id == parent_id:
                continue
            if args.apply:
                try:
                    local.execute(
                        "res.partner",
                        "write",
                        [child_id],
                        {"parent_id": parent_id},
                        context=IMPORT_CONTEXT,
                    )
                    stats["partners_parents_linked"] += 1
                except xmlrpc.client.Fault as exc:
                    print(f"[AVISO] Ignorando parent_id recursivo para '{p.get('name')}': {exc}")
            else:
                stats["partners_parents_linked"] += 1

    # 2. Fetch and sync Products
    online_product_fields = [
        f
        for f in [
            "id",
            "name",
            "type",
            "list_price",
            "standard_price",
            "default_code",
            "sale_ok",
            "purchase_ok",
            "description_sale",
            "description_purchase",
            "can_be_expensed",
        ]
        if f in product_fields_online
    ]
    raw_products = online.search_read("product.template", [("active", "=", True)], online_product_fields)
    stats["products_total_source"] = len(raw_products)

    local_products = local.search_read("product.template", [("active", "=", True)], ["id", "name", "type"])
    local_prod_by_key = {}
    for lpr in local_products:
        key = ((lpr.get("name") or "").strip().lower(), lpr.get("type") or "consu")
        if key not in local_prod_by_key:
            local_prod_by_key[key] = lpr["id"]

    for pr in raw_products:
        xmlid = f"product_{pr['id']}"
        cached_model, cached_id = local.xmlid_cache.get(xmlid, (None, None))
        target_id = None
        if cached_model == "product.template" and cached_id:
            if local.execute("product.template", "search", [("id", "=", cached_id)]):
                target_id = cached_id

        ptype = pr.get("type") or "service"
        key = ((pr.get("name") or "").strip().lower(), ptype)
        if not target_id and key in local_prod_by_key:
            target_id = local_prod_by_key[key]

        vals = {
            "name": (pr.get("name") or "").strip(),
            "type": ptype,
            "list_price": float(pr.get("list_price") or 0.0),
            "standard_price": float(pr.get("standard_price") or 0.0),
            "sale_ok": bool(pr.get("sale_ok")),
            "purchase_ok": bool(pr.get("purchase_ok")),
        }
        if pr.get("default_code"):
            vals["default_code"] = pr["default_code"]
        if pr.get("description_sale") and "description_sale" in product_fields_local:
            vals["description_sale"] = pr["description_sale"]
        if pr.get("description_purchase") and "description_purchase" in product_fields_local:
            vals["description_purchase"] = pr["description_purchase"]
        if "can_be_expensed" in product_fields_local and pr.get("can_be_expensed") is not None:
            vals["can_be_expensed"] = bool(pr["can_be_expensed"])

        if args.apply:
            if target_id:
                local.execute("product.template", "write", [target_id], vals, context=IMPORT_CONTEXT)
                local.register_xmlid(xmlid, "product.template", target_id)
                stats["products_updated"] += 1
            else:
                target_id = local.execute("product.template", "create", vals, context=IMPORT_CONTEXT)
                local.register_xmlid(xmlid, "product.template", target_id)
                stats["products_created"] += 1
            local_prod_by_key[key] = target_id
        else:
            stats["products_updated" if target_id else "products_created"] += 1

    mode_label = "APPLY (gravado)" if args.apply else "DRY-RUN (simulacao sem gravar)"
    print(f"\n=== Resultado {mode_label} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Sync Products, Customers and Vendors from Odoo Online to local Odoo 20."
    )
    parser.add_argument("--online-url", default=DEFAULT_ONLINE_URL)
    parser.add_argument("--online-api-key", default="")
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
    run_sync(args)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        sys.exit(1)

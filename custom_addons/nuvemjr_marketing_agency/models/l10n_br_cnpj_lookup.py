import logging
import re
import unicodedata

import requests
from erpbrasil.base.fiscal import cnpj_cpf
from markupsafe import escape

from odoo import models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_HTTP_HEADERS = {"User-Agent": "NuvemJr-Odoo/20.0 (contato@nuvemjr.com.br)"}
_TIMEOUT_SECONDS = 10


def _norm_text(value):
    raw = unicodedata.normalize("NFKD", (value or "").strip().lower())
    ascii_s = "".join(ch for ch in raw if not unicodedata.combining(ch))
    for ch in ("'", "`", "-", ".", ","):
        ascii_s = ascii_s.replace(ch, " ")
    return " ".join(ascii_s.split())


def _format_zip(raw_zip):
    digits = re.sub(r"\D", "", raw_zip or "")
    if len(digits) == 8:
        return f"{digits[:5]}-{digits[5:]}"
    return (raw_zip or "").strip()


def _format_phone(raw_phone):
    digits = re.sub(r"\D", "", raw_phone or "")
    if len(digits) == 10:
        return f"({digits[:2]}) {digits[2:6]}-{digits[6:]}"
    if len(digits) == 11:
        return f"({digits[:2]}) {digits[2:7]}-{digits[7:]}"
    return (raw_phone or "").strip()


def _fetch_brasilapi(digits):
    resp = requests.get(
        f"https://brasilapi.com.br/api/cnpj/v1/{digits}",
        headers=_HTTP_HEADERS,
        timeout=_TIMEOUT_SECONDS,
    )
    if resp.status_code == 404:
        return {"_not_found": True}
    resp.raise_for_status()
    payload = resp.json()
    ibge_raw = re.sub(r"\D", "", str(payload.get("codigo_municipio_ibge") or ""))
    street_parts = [
        (payload.get("descricao_tipo_de_logradouro") or "").strip(),
        (payload.get("logradouro") or "").strip(),
    ]
    street_name = " ".join(p for p in street_parts if p)
    return {
        "source": "BrasilAPI",
        "legal_name": (payload.get("razao_social") or "").strip(),
        "trade_name": (payload.get("nome_fantasia") or "").strip(),
        "street_name": street_name,
        "street_number": (payload.get("numero") or "").strip(),
        "street2": (payload.get("complemento") or "").strip(),
        "district": (payload.get("bairro") or "").strip(),
        "zip": _format_zip(payload.get("cep")),
        "ibge_code": ibge_raw.zfill(7) if ibge_raw else "",
        "city_name": (payload.get("municipio") or "").strip(),
        "uf": (payload.get("uf") or "").strip().upper(),
        "phone": _format_phone(payload.get("ddd_telefone_1")),
        "email": (payload.get("email") or "").strip().lower(),
        "situacao": (payload.get("descricao_situacao_cadastral") or "").strip(),
    }


def _fetch_receitaws(digits):
    resp = requests.get(
        f"https://receitaws.com.br/v1/cnpj/{digits}",
        headers=_HTTP_HEADERS,
        timeout=_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") == "ERROR":
        msg = payload.get("message") or "CNPJ não encontrado na ReceitaWS."
        raise UserError(msg)
    return {
        "source": "ReceitaWS",
        "legal_name": (payload.get("nome") or "").strip(),
        "trade_name": (payload.get("fantasia") or "").strip(),
        "street_name": (payload.get("logradouro") or "").strip(),
        "street_number": (payload.get("numero") or "").strip(),
        "street2": (payload.get("complemento") or "").strip(),
        "district": (payload.get("bairro") or "").strip(),
        "zip": _format_zip(payload.get("cep")),
        "ibge_code": "",
        "city_name": (payload.get("municipio") or "").strip(),
        "uf": (payload.get("uf") or "").strip().upper(),
        "phone": _format_phone((payload.get("telefone") or "").split("/")[0]),
        "email": (payload.get("email") or "").strip().lower(),
        "situacao": (payload.get("situacao") or "").strip(),
    }


def _fetch_cnpj_data(env, raw_cnpj):
    digits = re.sub(r"\D", "", raw_cnpj or "")
    if len(digits) != 14 or not cnpj_cpf.validar_cnpj(digits):
        raise UserError(
            env._("Informe um CNPJ válido (14 dígitos) antes de consultar.")
        )

    last_error = None
    try:
        data = _fetch_brasilapi(digits)
        if data.get("_not_found"):
            raise UserError(
                env._("CNPJ %s não encontrado na Receita Federal.", cnpj_cpf.formata(digits))
            )
        return digits, data
    except UserError:
        raise
    except Exception as exc:
        _logger.warning("BrasilAPI lookup failed for %s: %s", digits, exc)
        last_error = exc

    try:
        return digits, _fetch_receitaws(digits)
    except UserError:
        raise
    except Exception as exc:
        _logger.warning("ReceitaWS fallback failed for %s: %s", digits, exc)
        raise UserError(
            env._(
                "Não foi possível consultar o CNPJ agora (BrasilAPI: %s; ReceitaWS: %s). "
                "Tente novamente em alguns instantes.",
                last_error,
                exc,
            )
        ) from exc


def _resolve_location(env, data):
    country_br = env.ref("base.br", raise_if_not_found=False)
    state = False
    city = False
    if country_br and data.get("uf"):
        state = env["res.country.state"].search(
            [("country_id", "=", country_br.id), ("code", "=", data["uf"])],
            limit=1,
        )
    City = env["res.city"].sudo()
    if data.get("ibge_code") and "ibge_code" in City._fields:
        city = City.search([("ibge_code", "=", data["ibge_code"])], limit=1)
    if not city and data.get("city_name"):
        domain = [("country_id", "=", country_br.id)] if country_br else []
        if state:
            domain.append(("state_id", "=", state.id))
        target = _norm_text(data["city_name"])
        for candidate in City.search(domain):
            if _norm_text(candidate.name) == target:
                city = candidate
                break
    return country_br, state, city


def _build_partner_or_lead_vals(
    env,
    record,
    digits,
    data,
    *,
    name_field,
    email_field,
):
    country_br, state, city = _resolve_location(env, data)
    vals = {"vat": digits}
    if data.get("legal_name"):
        vals["legal_name"] = data["legal_name"]
    display_name = data.get("trade_name") or data.get("legal_name")
    if display_name and not record[name_field]:
        vals[name_field] = display_name
    if data.get("street_name"):
        vals["street_name"] = data["street_name"]
    if data.get("street_number"):
        vals["street_number"] = data["street_number"]
    if data.get("street2"):
        vals["street2"] = data["street2"]
    if data.get("district"):
        vals["district"] = data["district"]
    if data.get("zip"):
        vals["zip"] = data["zip"]
    if country_br:
        vals["country_id"] = country_br.id
    if state:
        vals["state_id"] = state.id
    if city:
        vals["city_id"] = city.id
        vals["city"] = city.name
    elif data.get("city_name"):
        vals["city"] = data["city_name"]
    if data.get("phone") and not record.phone:
        vals["phone"] = data["phone"]
    if data.get("email") and not record[email_field]:
        vals[email_field] = data["email"]
    return vals


def _post_cnpj_note(record, digits, data):
    situacao = data.get("situacao") or "Consultado"
    razao = data.get("legal_name") or "-"
    record.message_post(
        body=(
            f"<p><strong>Consulta CNPJ ({escape(data.get('source', 'Receita'))}):</strong> "
            f"{escape(cnpj_cpf.formata(digits))} — {escape(razao)} "
            f"(Situação cadastral: <em>{escape(situacao)}</em>).</p>"
        )
    )


class ResPartner(models.Model):
    _inherit = "res.partner"

    def action_nuvemjr_cnpj_search(self):
        self.ensure_one()
        raw = self.vat_formatted_cnpj or self.vat
        digits, data = _fetch_cnpj_data(self.env, raw)
        vals = _build_partner_or_lead_vals(
            self.env,
            self,
            digits,
            data,
            name_field="name",
            email_field="email",
        )
        self.write(vals)
        _post_cnpj_note(self, digits, data)
        return True


class CrmLead(models.Model):
    _inherit = "crm.lead"

    def action_nuvemjr_cnpj_search(self):
        self.ensure_one()
        digits, data = _fetch_cnpj_data(self.env, self.vat)
        vals = _build_partner_or_lead_vals(
            self.env,
            self,
            digits,
            data,
            name_field="partner_name",
            email_field="email_from",
        )
        self.write(vals)
        _post_cnpj_note(self, digits, data)
        return True

import io
import logging

from ofxparse import OfxParser

from odoo import models

_logger = logging.getLogger(__name__)


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    def _is_ofx_file(self, data_file):
        filename = (self.statement_filename or "").strip().lower()
        if filename.endswith((".ofx", ".qfx")):
            return True
        head = data_file[:512].upper() if isinstance(data_file, (bytes, bytearray)) else b""
        return b"OFXHEADER:" in head or b"<OFX>" in head

    def _parse_file(self, data_file):
        if not self._is_ofx_file(data_file):
            return super()._parse_file(data_file)

        ofx = OfxParser.parse(io.BytesIO(data_file))
        results = []
        for account in getattr(ofx, "accounts", None) or [ofx.account]:
            if not account or not getattr(account, "statement", None):
                continue
            stmt = account.statement
            transactions = []
            total_amt = 0.0
            for idx, tx in enumerate(getattr(stmt, "transactions", None) or [], start=1):
                amt = float(tx.amount)
                total_amt += amt
                tx_date = tx.date.date() if hasattr(tx.date, "date") else tx.date
                label = " - ".join(
                    part for part in ((tx.payee or "").strip(), (tx.memo or "").strip()) if part
                ) or str(tx.id or idx)
                tx_vals = {
                    "payment_ref": label,
                    "date": tx_date,
                    "amount": amt,
                    "unique_import_id": (
                        f"{account.account_id}-{tx.id}" if tx.id else False
                    ),
                }
                if tx.memo:
                    tx_vals["note"] = tx.memo
                transactions.append(tx_vals)

            end_date = getattr(stmt, "end_date", None) or getattr(stmt, "start_date", None)
            stmt_date = end_date.date() if hasattr(end_date, "date") else end_date
            if not stmt_date and transactions:
                stmt_date = max(t["date"] for t in transactions if t.get("date"))

            balance_end = float(getattr(stmt, "balance", 0.0) or 0.0)
            balance_start = round(balance_end - total_amt, 2)
            currency_code = (getattr(stmt, "currency", None) or "BRL").upper()
            account_number = getattr(account, "account_id", None) or getattr(account, "number", None)

            stmt_vals = {
                "name": self.statement_filename or f"OFX {stmt_date or ''}".strip(),
                "date": stmt_date,
                "balance_start": balance_start,
                "balance_end_real": balance_end,
                "transactions": transactions,
            }
            results.append((currency_code, account_number, [stmt_vals]))

        if not results:
            return super()._parse_file(data_file)
        return results if len(results) > 1 else results[0]

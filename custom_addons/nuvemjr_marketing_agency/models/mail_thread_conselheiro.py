from odoo import models
from odoo.fields import Domain


class BaseConselheiroChatter(models.AbstractModel):
    _inherit = "base"

    def _mail_get_operation_for_mail_message_operation(self, message_operation):
        """Permite que Conselheiros comentem no Chatter de registros em que têm leitura."""
        if (
            message_operation == "create"
            and not self.env.su
            and self.env.user.is_nuvemjr_conselheiro
        ):
            return ((Domain.TRUE, "read"),)
        return super()._mail_get_operation_for_mail_message_operation(message_operation)

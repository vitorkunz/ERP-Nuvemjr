from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def get_frontend_session_info(self):
        """Expõe o nome do usuário autenticado para o cartão de portal da página inicial."""
        session_info = super().get_frontend_session_info()
        user = self.env.user
        if session_info.get("uid") and user and not user._is_public():
            session_info["user_name"] = user.name
        return session_info

from odoo import models
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def color_scheme(self):
        """Retorna o esquema de cores ativo ('dark' ou 'light') para o webclient."""
        cookie_scheme = request.cookies.get("color_scheme") if request else None
        if cookie_scheme in ("dark", "light"):
            return cookie_scheme
        if request and request.session.uid:
            if bool(getattr(self.env.user, "social_dark_mode", False)):
                request.future_response.set_cookie(
                    "color_scheme", "dark", max_age=31536000
                )
                return "dark"
        return "light"

    def session_info(self):
        """Expõe color_scheme na sessão do webclient para sincronizar o alternador."""
        result = super().session_info()
        result["color_scheme"] = self.color_scheme()
        return result

    def get_frontend_session_info(self):
        """Expõe o nome do usuário autenticado para o cartão de portal da página inicial."""
        session_info = super().get_frontend_session_info()
        user = self.env.user
        if session_info.get("uid") and user and not user._is_public():
            session_info["user_name"] = user.name
        return session_info

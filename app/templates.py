import os
from fastapi.templating import Jinja2Templates
from starlette.requests import Request
from starlette.responses import Response


_dir = os.path.join(os.path.dirname(__file__), "templates")
_jinja = Jinja2Templates(directory=_dir)


class _CompatTemplates:
    """
    Thin wrapper that accepts the old Starlette <0.36 calling convention
        TemplateResponse("name.html", {"request": req, ...})
    and forwards it to the new Starlette 1.x convention
        TemplateResponse(request, "name.html", context={...})
    so all existing router code continues to work unchanged.
    """

    def TemplateResponse(
        self,
        name_or_request,
        context_or_name=None,
        *,
        context: dict | None = None,
        status_code: int = 200,
        headers: dict | None = None,
        media_type: str | None = None,
        background=None,
    ) -> Response:
        # Old form: TemplateResponse("name.html", {"request": req, ...})
        if isinstance(name_or_request, str):
            name = name_or_request
            ctx = context_or_name or {}
            req = ctx.get("request")
        # New form: TemplateResponse(request, "name.html", context={...})
        else:
            req = name_or_request
            name = context_or_name
            ctx = context or {}
            ctx.setdefault("request", req)

        return _jinja.TemplateResponse(
            request=req,
            name=name,
            context={k: v for k, v in ctx.items() if k != "request"},
            status_code=status_code,
            headers=headers,
            media_type=media_type,
            background=background,
        )


templates = _CompatTemplates()

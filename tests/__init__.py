from __future__ import annotations

from nex_init import install_tier1_router

_ROUTER = install_tier1_router(globals(), __file__, __name__)
__getattr__ = _ROUTER.__getattr__
__dir__ = _ROUTER.__dir__
__all__ = _ROUTER.all_exports

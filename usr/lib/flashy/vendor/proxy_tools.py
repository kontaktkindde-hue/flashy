"""Minimaler Ersatz für das Paket „proxy_tools“, das pywebview nur für @module_property braucht.

Macht eine Funktion zu einer Modul-Eigenschaft: `webview.screens` ruft die Funktion bei jedem Zugriff auf.
"""
import sys


def module_property(func):
    mod = sys.modules[func.__module__]
    if not getattr(type(mod), "_flashy_props", False):
        mod.__class__ = type(type(mod).__name__, (type(mod),), {"_flashy_props": True})
    setattr(type(mod), func.__name__, property(lambda _self: func()))
    return func


__all__ = ["module_property"]

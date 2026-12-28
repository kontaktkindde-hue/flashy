"""Prüfbericht als einzelne HTML-Datei zum Ausdrucken oder Weitergeben."""
from __future__ import annotations

from html import escape

from . import __version__
from .i18n import T, get_lang
from .util import human_size

CSS = """body{font:14px/1.45 system-ui,"Segoe UI",Ubuntu,sans-serif;color:#17191b;max-width:900px;margin:40px auto;padding:0 24px}
h1{font-size:22px;margin:0 0 4px}p{margin:0 0 20px;color:#555}dl{display:grid;grid-template-columns:160px 1fr;gap:5px 16px;margin:0 0 26px}
dt{color:#555}dd{margin:0;overflow-wrap:anywhere}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px 10px 8px 0;border-bottom:1px solid #ccc;vertical-align:top}
th{font-size:12px;color:#555}.ok{color:#17703f;font-weight:600}.bad{color:#b3261e;font-weight:600}small{display:block;color:#555}
footer{margin-top:26px;font-size:12px;color:#555}@media print{body{margin:0;max-width:none}}"""


def build(summary: dict, company: str = "") -> str:
    rows = []
    for n, r in enumerate(summary["results"], 1):
        s = r["summary"]
        if r["ok"] and s.get("verified"):
            state, cls = T("Geschrieben und geprüft", "Written and verified"), "ok"
        elif r["ok"]:
            state, cls = T("Geschrieben, nicht geprüft", "Written, not verified"), "ok"
        else:
            state, cls = T("Fehlgeschlagen", "Failed"), "bad"
        note = f"<small>{escape(r['msg'])}</small>" if r["msg"] else ""
        secs = f"{s['seconds']:.0f} s" if s.get("seconds") else "–"
        rows.append(f"<tr><td>{n}</td><td>{escape(r['name'] or r['path'])}<small>{escape(r['model'])}</small></td>"
                    f"<td>{escape(r['serial'] or '–')}</td><td>{human_size(r['size'])}</td><td>{secs}</td>"
                    f"<td><span class='{cls}'>{state}</span>{note}</td></tr>")
    facts = [(T("Firma", "Company"), company), (T("Datum", "Date"), summary["started"]),
             (T("Abbild", "Image"), summary["image"]), ("SHA-256", summary["image_sha256"]),
             (T("Ergebnis", "Result"), T("{g} von {n} Sticks in Ordnung", "{g} of {n} drives OK",
                                         g=sum(r["ok"] for r in summary["results"]), n=len(summary["results"])))]
    head = [T("Nr.", "No."), T("Stick", "Drive"), T("Seriennummer", "Serial number"), T("Größe", "Size"),
            T("Dauer", "Time"), T("Ergebnis", "Result")]
    title = T("Prüfbericht USB-Sticks", "USB drive report")
    return (f"<!doctype html><html lang='{get_lang()}'><meta charset='utf-8'><title>{title}</title><style>{CSS}</style>"
            f"<h1>{title}</h1><p>{T('Geprüft heißt: nach dem Schreiben zurückgelesen und verglichen.', 'Verified means: read back after writing and compared.')}</p>"
            f"<dl>{''.join(f'<dt>{k}</dt><dd>{escape(v)}</dd>' for k, v in facts if v)}</dl>"
            f"<table><tr>{''.join(f'<th>{h}</th>' for h in head)}</tr>{''.join(rows)}</table>"
            f"<footer>Flashy {__version__} · kindde.de</footer></html>")

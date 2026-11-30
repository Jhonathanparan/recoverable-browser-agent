"""Render a fictional accounts payable portal for the browser worker."""
from html import escape
from typing import Literal

PORTAL = "https://accounts-payable.test"
PortalFault = Literal["missing-total", "wrong-total"]

PAGES = {
    "/": ("Accounts payable", [("Archive", "/archive"), ("Vendors", "/vendors")], ""),
    "/archive": ("Previous quarter", [], ""),
    "/vendors": ("Vendors", [("Cedar Courier", "/vendors/cedar")], ""),
    "/vendors/cedar": (
        "Cedar Courier",
        [("Invoice INV-103", "/invoices/INV-103"), ("Invoice INV-104", "/invoices/INV-104")],
        "",
    ),
    "/invoices/INV-103": ("Invoice INV-103", [], "USD 5000"),
    "/invoices/INV-104": ("Invoice INV-104", [], "USD 6725"),
}


def render(path: str, fault: PortalFault | None = None) -> str | None:
    if path not in PAGES:
        return None
    title, links, total = PAGES[path]
    nav = "".join(f'<li><a href="{href}">{escape(label)}</a></li>' for label, href in links)
    body = f'<!doctype html><html lang="en"><title>{title}</title><main><h1>{title}</h1><ul>{nav}</ul>'
    if total and fault != "missing-total":
        if fault == "wrong-total":
            currency, cents = total.split()
            total = f"{currency} {int(cents) + 1}"
        body += f'<p data-testid="invoice-total">{total}</p>'
    return body + "</main></html>"

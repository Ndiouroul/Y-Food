"""Passerelle de paiement centralisée (paiements « option 2 » : tout passe par la plateforme).

Le client paie une seule fois (plats + livraison + frais de service) sur le compte de la plateforme ; la plateforme
reverse ensuite à chaque restaurant et à Y-Transit leur part, commission déduite (services/settlement.py).

Fournisseurs (``PAYMENT_PROVIDER``) :

- ``simulated`` (défaut) : aucun argent réel. Le lien de paiement mène à la page de simulation du front-end, qui
  confirme ou refuse le paiement ; les reversements sont réputés effectués. Sert aux essais de bout en bout.
- ``paydunya`` : agrégateur sénégalais (Orange Money, Wave, Free Money, carte). Facture de paiement
  (« checkout invoice »), notification de paiement (IPN) vérifiée par le hachage SHA-512 de la clé principale, puis
  relecture de la facture auprès de PayDunya avant toute confirmation ; reversements par l'API de déboursement.
  Configuration : PAYDUNYA_MODE (test | live), PAYDUNYA_MASTER_KEY, PAYDUNYA_PRIVATE_KEY, PAYDUNYA_TOKEN.
  **À vérifier avec la documentation remise par PayDunya** (adresses, champs, codes de mode de retrait) avant la
  mise en production : l'adaptateur suit leur API publique telle que connue à la rédaction.

Règle constante : un paiement n'est jamais confirmé sur la foi d'une redirection du navigateur, seulement par une
notification serveur vérifiée (ou, en simulation, par l'action explicite de la page de simulation).
"""
import hashlib
import hmac
import logging

import requests
from flask import current_app

from ..utils import DomainError, token

log = logging.getLogger("yfood.paygate")
TIMEOUT = 15
WITHDRAW_MODES = {"wave": "wave-senegal", "orange_money": "orange-money-senegal", "free_money": "free-money-senegal"}


class PaymentUnavailable(Exception):
    """Fournisseur injoignable : nouvel essai plus tard."""


def provider():
    return (current_app.config.get("PAYMENT_PROVIDER") or "simulated").lower()


def is_simulated():
    return provider() == "simulated"


def _front(path):
    base = (current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    return f"{base}{path}"


# ------------------------------------------------------------------ encaissement
def create_invoice(pay, description, items=()):
    """Crée la demande de paiement chez le fournisseur. Retourne (url de paiement, jeton du fournisseur)."""
    if is_simulated():
        tok = "sim_" + token(18)
        return _front(f"/paiement/simulation/{tok}"), tok
    if provider() == "paydunya":
        return _paydunya_invoice(pay, description, items)
    raise DomainError("Fournisseur de paiement non configuré.")


def _pd_base():
    mode = (current_app.config.get("PAYDUNYA_MODE") or "test").lower()
    return "https://app.paydunya.com/api" if mode == "live" else "https://app.paydunya.com/sandbox-api"


def _pd_headers():
    cfg = current_app.config
    return {"Content-Type": "application/json", "PAYDUNYA-MASTER-KEY": cfg.get("PAYDUNYA_MASTER_KEY") or "",
            "PAYDUNYA-PRIVATE-KEY": cfg.get("PAYDUNYA_PRIVATE_KEY") or "",
            "PAYDUNYA-TOKEN": cfg.get("PAYDUNYA_TOKEN") or ""}


def _pd_post(path, payload):
    try:
        r = requests.post(f"{_pd_base()}{path}", json=payload, headers=_pd_headers(), timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise PaymentUnavailable(str(exc)[:200])
    if r.status_code >= 500:
        raise PaymentUnavailable(f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise PaymentUnavailable("Réponse illisible du fournisseur.")


def _paydunya_invoice(pay, description, items):
    data = _pd_post("/v1/checkout-invoice/create", {
        "invoice": {"total_amount": int(pay.amount), "description": description[:250],
                    "items": {f"item_{i}": it for i, it in enumerate(items)}},
        "store": {"name": current_app.config.get("PLATFORM_NAME") or "Y-Food"},
        "custom_data": {"reference": pay.reference},
        "actions": {"cancel_url": _front(f"/suivi/{pay.reference}?paiement=annule"),
                    "return_url": _front(f"/suivi/{pay.reference}"),
                    "callback_url": f"{(current_app.config.get('PUBLIC_BASE_URL') or '').rstrip('/')}"
                                    "/api/v1/webhooks/paydunya"}})
    if str(data.get("response_code")) != "00":
        raise DomainError(f"Paiement impossible : {data.get('response_text') or 'refus du fournisseur'}"[:200])
    return str(data.get("response_text") or ""), str(data.get("token") or "")


def verify_paydunya_ipn(form):
    """IPN PayDunya (formulaire ``data[...]``) : contrôle du hachage, puis relecture de la facture chez PayDunya.
    Retourne (jeton, statut, montant) ; lève DomainError si la notification n'est pas authentique."""
    master = (current_app.config.get("PAYDUNYA_MASTER_KEY") or "").encode()
    expected = hashlib.sha512(master).hexdigest()
    if not master or not hmac.compare_digest(expected, str(form.get("data[hash]") or "")):
        raise DomainError("Notification de paiement non authentique.")
    tok = str(form.get("data[invoice][token]") or "")[:80]
    try:
        r = requests.get(f"{_pd_base()}/v1/checkout-invoice/confirm/{tok}", headers=_pd_headers(), timeout=TIMEOUT)
        data = r.json()
    except (requests.RequestException, ValueError) as exc:
        raise PaymentUnavailable(str(exc)[:200])
    invoice = data.get("invoice") or {}
    return tok, str(data.get("status") or "").lower(), invoice.get("total_amount")


# ------------------------------------------------------------------ reversements
def disburse(payout):
    """Envoie un reversement. Retourne (statut, référence) : statut ∈ paid | processing | failed."""
    if is_simulated():
        return "paid", "sim_" + token(10)
    if provider() == "paydunya":
        mode = WITHDRAW_MODES.get(payout.method)
        if not mode:
            return "failed", "Mode de reversement non pris en charge."
        data = _pd_post("/v2/disburse/get-invoice", {"account_alias": payout.account, "amount": int(payout.amount),
                                                       "withdraw_mode": mode})
        if str(data.get("response_code")) != "00":
            return "failed", str(data.get("response_text") or "refus")[:200]
        done = _pd_post("/v2/disburse/submit-invoice", {"disburse_invoice": data.get("disburse_token"),
                                                          "disburse_id": payout.reference})
        status = str(done.get("status") or done.get("response_text") or "").lower()
        if str(done.get("response_code")) == "00" and status in ("success", "completed"):
            return "paid", str(done.get("transaction_id") or data.get("disburse_token") or "")[:80]
        if str(done.get("response_code")) == "00":
            return "processing", str(data.get("disburse_token") or "")[:80]
        return "failed", str(done.get("response_text") or "refus")[:200]
    return "failed", "Fournisseur de paiement non configuré."

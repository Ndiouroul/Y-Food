"""Plan comptable et règles d'imputation de Y-Food.

Deux familles de livres dans le même grand livre, séparées par la dimension ``scope_id`` :
- livres de chaque établissement : scope_id = identifiant de l'établissement (vue consolidée d'un
  propriétaire = liste de ses établissements) ;
- livres de la plateforme Y-Food : scope_id = "platform" (abonnements).

Autres dimensions : party_id = client / compte / fournisseur, item_id = commande / achat, category = nature.

Principes (README 1 §10, README 2 §11) :
- la commande n'est pas une vente : le produit n'est constaté qu'à la remise effective (servie, retirée,
  livrée confirmée par Y-Transit) ;
- un paiement encaissé n'est pas une vente : il solde la créance client (4111), même s'il arrive avant ;
- les frais de livraison Y-Transit et les frais de service ne sont jamais un produit de l'établissement :
  ils sont dus à leur bénéficiaire (4672, 4673) ;
- un remboursement après la vente passe en 709, avant la vente il annule simplement l'encaissement.
"""
from decimal import Decimal

from ..utils import money

CHART = {
    "101": ("Capital / apports", "equity"),
    "401": ("Fournisseurs de denrées", "liability"),
    "411": ("Clients professionnels", "asset"),
    "4111": ("Clients — commandes", "asset"),
    "4117": ("Y-Transit — paiements à la livraison à recevoir", "asset"),
    "4672": ("Y-Transit — frais de livraison à reverser", "liability"),
    "4673": ("Y-Food — frais de service à reverser", "liability"),
    "4675": ("Y-Food — encaissements à reverser à l'établissement", "asset"),
    "4676": ("Plateforme — sommes dues aux bénéficiaires et aux clients", "liability"),
    "521": ("Banque", "asset"),
    "5215": ("Wave", "asset"),
    "5216": ("Orange Money", "asset"),
    "5217": ("Compte de la passerelle de paiement (PayDunya)", "asset"),
    "571": ("Caisse", "asset"),
    "601": ("Achats de denrées", "expense"),
    "62": ("Charges d'exploitation", "expense"),
    "6226": ("Commissions des opérateurs de paiement", "expense"),
    "6228": ("Package Y-Food de l'établissement", "expense"),
    "701": ("Ventes alimentaires aux clients", "revenue"),
    "702": ("Ventes aux professionnels", "revenue"),
    "7062": ("Abonnements Y-Food", "revenue"),
    "7063": ("Commissions de la plateforme", "revenue"),
    "7064": ("Frais de service de la plateforme", "revenue"),
    "709": ("Remboursements accordés", "revenue"),
}
REVENUE_ACCOUNTS = ("701", "702", "7062", "7063", "7064", "709")
COST_ACCOUNTS = ("601", "6226")
EXPENSE_ACCOUNTS = ("62", "6228")
TREASURY_ACCOUNTS = ("521", "5215", "5216", "5217", "571")
RECEIVABLE_ACCOUNTS = ("4111", "411", "4117", "4675")
PAYABLE_ACCOUNTS = ("401", "4672", "4673", "4676")
NON_NEGATIVE_ACCOUNTS = ("571",)

# « platform » : paiement centralisé — l'argent est chez la plateforme, qui le doit à l'établissement (4675).
METHODS = {"bank": "521", "wave": "5215", "orange_money": "5216", "cash": "571", "card": "521", "cod": "4117",
           "platform": "4675"}

LABELS = {
    "order.completed": "Vente constatée", "order.payment.confirmed": "Encaissement commande",
    "order.payment.refunded": "Remboursement commande", "order.cod.remitted": "Reversement Y-Transit (paiement à la livraison)",
    "transit.fees.settled": "Règlement des frais de livraison Y-Transit",
    "service_fees.settled": "Reversement des frais de service",
    "purchase.received": "Achat de denrées", "purchase.paid": "Règlement fournisseur",
    "supply.delivered": "Vente à un professionnel", "supply.payment.received": "Règlement client professionnel",
    "supply.received": "Achat auprès d'un fournisseur Y-Food", "supply.payment.sent": "Règlement fournisseur Y-Food",
    "expense.recorded": "Charge d'exploitation",
    "subscription.activated": "Abonnement Y-Food", "subscription.refunded": "Remboursement d'abonnement",
    "subscription.charged": "Package Y-Food de l'établissement",
    "settlement.recorded": "Commission et frais de service retenus par la plateforme",
    "payout.paid": "Reversement de la plateforme",
    "platform.checkout.paid": "Paiement client encaissé par la plateforme",
    "platform.revenue": "Commission et frais de service de la plateforme",
    "platform.payout": "Reversement à un bénéficiaire", "platform.refund": "Remboursement client",
    "manual": "Écriture manuelle autorisée", "reversal": "Contre-passation",
}


def pair(debit, credit, amount):
    amount = money(amount)
    if amount == 0 or debit is None or credit is None or debit == credit:
        return []
    if amount < 0:
        debit, credit, amount = credit, debit, -amount
    return [(debit, amount, Decimal("0")), (credit, Decimal("0"), amount)]


def _d(p, key):
    return money(p.get(key) or 0)


def rules(event_type, p):
    amount = _d(p, "amount")
    method = METHODS.get(p.get("method"))
    if event_type == "order.completed":
        goods, delivery, service = _d(p, "goods"), _d(p, "delivery_fee"), _d(p, "service_fee")
        total = goods + delivery + service
        if total <= 0:
            return []
        lines = [("4111", total, Decimal("0"))]
        for account, value in (("701", goods), ("4672", delivery), ("4673", service)):
            if value > 0:
                lines.append((account, Decimal("0"), value))
        return lines
    if event_type == "order.payment.confirmed":
        return pair(method, "4111", amount)
    if event_type == "order.payment.refunded":
        return pair("709" if p.get("after_sale") else "4111", method, amount)
    if event_type == "order.cod.remitted":
        return pair(method, "4117", amount)
    if event_type == "transit.fees.settled":
        return pair("4672", method, amount)
    if event_type == "service_fees.settled":
        return pair("4673", method, amount)
    if event_type == "purchase.received":
        return pair("601", method if p.get("paid") else "401", amount)
    if event_type == "purchase.paid":
        return pair("401", method, amount)
    if event_type == "supply.delivered":
        return pair("411", "702", amount)
    if event_type == "supply.payment.received":
        return pair(method, "411", amount)
    if event_type == "supply.received":
        return pair("601", "401", amount)
    if event_type == "supply.payment.sent":
        return pair("401", method, amount)
    if event_type == "expense.recorded":
        return pair("6226" if p.get("category") == "payment_fees" else "62", method, amount)
    if event_type == "subscription.activated":
        return pair(method, "7062", amount)
    if event_type == "subscription.charged":  # livres de l'établissement qui a souscrit
        return pair("6228", method, amount)
    if event_type == "subscription.refunded":
        return pair("709", method, amount)
    # ---- paiements centralisés : livres de l'établissement
    if event_type == "settlement.recorded":
        commission, service = _d(p, "commission"), _d(p, "service_fee")
        if commission + service <= 0:
            return []
        lines = [(acc, v, Decimal("0")) for acc, v in (("6226", commission), ("4673", service)) if v > 0]
        return lines + [("4675", Decimal("0"), commission + service)]
    if event_type == "payout.paid":
        return pair(method, "4675", amount)
    # ---- paiements centralisés : livres de la plateforme (scope_id = "platform")
    if event_type == "platform.checkout.paid":
        return pair("5217", "4676", amount)
    if event_type == "platform.revenue":
        commission, service = _d(p, "commission"), _d(p, "service_fee")
        if commission + service <= 0:
            return []
        return [("4676", commission + service, Decimal("0"))] + [
            (acc, Decimal("0"), v) for acc, v in (("7063", commission), ("7064", service)) if v > 0]
    if event_type in ("platform.payout", "platform.refund"):
        return pair("4676", "5217", amount)
    return []


def extra_dashboard(period, position):
    s = lambda v: str(money(v))  # noqa: E731
    return {
        "sales_revenue": s(-period["701"]), "b2b_revenue": s(-period["702"]),
        "subscription_revenue": s(-period["7062"]), "refunds": s(period["709"]),
        "purchases": s(period["601"]),
        "customer_balance": s(position["4111"]), "delivery_fees_due": s(-position["4672"]),
        "service_fees_due": s(-position["4673"]), "cod_receivable": s(position["4117"]),
    }

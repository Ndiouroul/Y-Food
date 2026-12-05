"""Plan comptable et règles d'imputation de Y-Food.

Deux familles de livres dans le même grand livre, séparées par la dimension ``scope_id`` :
- livres de chaque établissement : scope_id = identifiant de l'établissement (vue consolidée d'un
  propriétaire = liste de ses établissements) ;
- livres de la plateforme Y-Food : scope_id = "platform" (abonnements, services IA, rémunérations GPU).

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
    "4252": ("Contributeurs GPU — rémunérations dues", "liability"),
    "4672": ("Y-Transit — frais de livraison à reverser", "liability"),
    "4673": ("Y-Food — frais de service à reverser", "liability"),
    "4674": ("Établissements — règlements par portefeuille GPU à reverser", "liability"),
    "4675": ("Y-Food — règlements par portefeuille GPU à recevoir", "asset"),
    "521": ("Banque", "asset"),
    "5215": ("Wave", "asset"),
    "5216": ("Orange Money", "asset"),
    "571": ("Caisse", "asset"),
    "601": ("Achats de denrées", "expense"),
    "6052": ("Rémunération des contributions GPU", "expense"),
    "62": ("Charges d'exploitation", "expense"),
    "6226": ("Commissions des opérateurs de paiement", "expense"),
    "701": ("Ventes alimentaires aux clients", "revenue"),
    "702": ("Ventes aux professionnels", "revenue"),
    "7062": ("Abonnements Y-Food", "revenue"),
    "7063": ("Services IA facturés", "revenue"),
    "709": ("Remboursements accordés", "revenue"),
}
REVENUE_ACCOUNTS = ("701", "702", "7062", "7063", "709")
COST_ACCOUNTS = ("601", "6052", "6226")
EXPENSE_ACCOUNTS = ("62",)
TREASURY_ACCOUNTS = ("521", "5215", "5216", "571")
RECEIVABLE_ACCOUNTS = ("4111", "411", "4117", "4675")
PAYABLE_ACCOUNTS = ("401", "4252", "4672", "4673", "4674")
NON_NEGATIVE_ACCOUNTS = ("571",)

METHODS = {"bank": "521", "wave": "5215", "orange_money": "5216", "cash": "571", "card": "521",
           "gpu_wallet": "4675", "cod": "4117"}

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
    "ai.statement.paid": "Relevé de services IA", "gpu.contribution.credited": "Contribution GPU rémunérée",
    "gpu.wallet.spent": "Paiement par portefeuille GPU", "gpu.withdrawal.completed": "Retrait de rémunération GPU",
    "gpu.wallet.settled": "Reversement des paiements par portefeuille GPU",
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
        return pair("4252" if p.get("method") == "gpu_wallet" else method, "7062", amount)
    if event_type == "subscription.refunded":
        return pair("709", method, amount)
    if event_type == "ai.statement.paid":
        return pair("4252" if p.get("method") == "gpu_wallet" else method, "7063", amount)
    if event_type == "gpu.contribution.credited":
        return pair("6052", "4252", amount)
    if event_type == "gpu.wallet.spent":
        return pair("4252", "4674", amount)
    if event_type == "gpu.wallet.settled":
        return pair("4674", method, amount) if p.get("side") == "platform" else pair(method, "4675", amount)
    if event_type == "gpu.withdrawal.completed":
        return pair("4252", method, amount)
    return []


def extra_dashboard(period, position):
    s = lambda v: str(money(v))  # noqa: E731
    return {
        "sales_revenue": s(-period["701"]), "b2b_revenue": s(-period["702"]),
        "subscription_revenue": s(-period["7062"]), "ai_revenue": s(-period["7063"]), "refunds": s(period["709"]),
        "purchases": s(period["601"]), "gpu_rewards": s(period["6052"]),
        "customer_balance": s(position["4111"]), "delivery_fees_due": s(-position["4672"]),
        "service_fees_due": s(-position["4673"]), "cod_receivable": s(position["4117"]),
        "gpu_wallets": s(-position["4252"]),
    }

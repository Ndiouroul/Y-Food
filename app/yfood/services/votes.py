"""Votes des clients pour les établissements : échelle relative de 0 à 9 étoiles, par demi-étoile.

- 0 vote → 0 étoile ; l'établissement le plus voté → 9 étoiles ;
- les autres se placent sur les 18 positions intermédiaires (0,5 ; 1 ; … ; 9) au prorata de leurs votes :
  étoiles = arrondi_à_0,5(9 × votes / votes_du_plus_voté).
Les positions bougent avec les votes : les meilleurs établissements émergent. Un vote par compte, retirable.
"""
from flask import g, has_app_context
from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import Establishment, EstablishmentVote
from ..utils import DomainError
from .common import audit

MAX_STARS = 9


def leader_votes():
    """Votes de l'établissement en ligne le plus voté (mis en cache le temps d'une requête)."""
    if has_app_context() and "yf_leader_votes" in g:
        return g.yf_leader_votes
    top = Session.scalar(select(func.max(Establishment.vote_count)).where(Establishment.status == "published")) or 0
    if has_app_context():
        g.yf_leader_votes = top
    return top


def stars(votes, leader=None):
    """Position sur l'échelle de 0 à 9 étoiles, par pas de 0,5."""
    leader = leader_votes() if leader is None else leader
    if not votes or not leader:
        return 0.0
    return min(float(MAX_STARS), round(MAX_STARS * votes / leader * 2) / 2)


def has_voted(user, est):
    if not user:
        return False
    return Session.scalar(select(EstablishmentVote.id).where(EstablishmentVote.user_id == user.id,
                                                             EstablishmentVote.establishment_id == est.id)) is not None


def toggle(user, est):
    """Vote (ou retire son vote) pour un établissement en ligne. Renvoie (a_voté, nombre_de_votes)."""
    if est.status != "published":
        raise DomainError("Établissement indisponible.")
    if est.account and est.account.owner_user_id == user.id:
        raise DomainError("Vous ne pouvez pas voter pour votre propre établissement.")
    est = Session.scalar(lock_row(select(Establishment).where(Establishment.id == est.id)))
    vote = Session.scalar(select(EstablishmentVote).where(EstablishmentVote.user_id == user.id,
                                                          EstablishmentVote.establishment_id == est.id))
    if vote:
        Session.delete(vote)
        voted = False
    else:
        Session.add(EstablishmentVote(user_id=user.id, establishment_id=est.id))
        voted = True
    Session.flush()
    est.vote_count = Session.scalar(select(func.count()).select_from(EstablishmentVote)
                                    .where(EstablishmentVote.establishment_id == est.id)) or 0
    if has_app_context():
        g.pop("yf_leader_votes", None)
    audit(user, "establishment.vote" if voted else "establishment.unvote", "establishment", est.id)
    return voted, est.vote_count

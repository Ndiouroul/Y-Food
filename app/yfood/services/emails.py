"""Contrôle des adresses e-mail saisies (personnel, structure, établissement).

Chaque refus donne la cause exacte à la personne qui saisit l'adresse : format, domaine réservé ou jetable,
faute de frappe probable sur un fournisseur connu. Les doublons sont contrôlés par chaque service (équipe,
structures), qui sait ce que « déjà utilisée » veut dire dans son contexte.
"""
import re

from ..utils import DomainError

LOCAL_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+$")
LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

# Domaines qui ne reçoivent jamais de courrier (RFC 2606 / 6761).
RESERVED = {"example.com", "example.net", "example.org", "localhost"}
RESERVED_TLDS = {"invalid", "localhost", "example"}
# Boîtes jetables : l'invitation ou les avis n'arriveraient à personne de joignable.
DISPOSABLE = {"mailinator.com", "yopmail.com", "yopmail.fr", "guerrillamail.com", "10minutemail.com",
              "temp-mail.org", "tempmail.com", "trashmail.com", "getnada.com", "dispostable.com",
              "maildrop.cc", "sharklasers.com", "throwawaymail.com", "fakeinbox.com", "jetable.org"}
# Fautes de frappe fréquentes → domaine probable.
TYPOS = {"gmial.com": "gmail.com", "gmal.com": "gmail.com", "gamil.com": "gmail.com", "gmail.co": "gmail.com",
         "gmail.fr": "gmail.com", "gmaill.com": "gmail.com", "gnail.com": "gmail.com", "gmail.con": "gmail.com",
         "gmail.cm": "gmail.com", "hotmial.com": "hotmail.com", "hotmail.co": "hotmail.com",
         "hotmal.com": "hotmail.com", "hotmail.con": "hotmail.com", "yahooo.fr": "yahoo.fr",
         "yaho.fr": "yahoo.fr", "yahoo.con": "yahoo.com", "yaho.com": "yahoo.com", "outlok.com": "outlook.com",
         "outlook.co": "outlook.com", "outlook.con": "outlook.com", "iclod.com": "icloud.com"}


def check_address(value, label="Adresse e-mail"):
    """Adresse normalisée (minuscules) ou DomainError expliquant pourquoi elle n'est pas acceptable."""
    email = (value or "").strip().lower()
    if not email:
        raise DomainError(f"{label} : requise.")
    if " " in email:
        raise DomainError(f"{label} : « {email} » contient un espace.")
    if email.count("@") != 1:
        raise DomainError(f"{label} : « {email} » doit contenir un seul @ (ex. prenom@gmail.com).")
    local, domain = email.split("@")
    if not local or not domain:
        raise DomainError(f"{label} : « {email} » est incomplète (ex. prenom@gmail.com).")
    if len(email) > 254 or len(local) > 64:
        raise DomainError(f"{label} : adresse trop longue.")
    if not LOCAL_RE.match(local) or local.startswith(".") or local.endswith(".") or ".." in local:
        raise DomainError(f"{label} : la partie avant @ de « {email} » contient des caractères non acceptés.")
    labels = domain.split(".")
    if len(labels) < 2 or not all(LABEL_RE.match(part) for part in labels):
        raise DomainError(f"{label} : le domaine « {domain} » n'est pas valide (ex. gmail.com).")
    tld = labels[-1]
    if len(tld) < 2 or tld.isdigit():
        raise DomainError(f"{label} : le domaine « {domain} » n'a pas d'extension valide (.com, .sn, .fr…).")
    if domain in TYPOS:
        raise DomainError(f"{label} : « {domain} » semble mal orthographié. Vouliez-vous dire {local}@{TYPOS[domain]} ?")
    if domain in RESERVED or tld in RESERVED_TLDS:
        raise DomainError(f"{label} : le domaine « {domain} » ne reçoit pas de courrier.")
    if domain in DISPOSABLE:
        raise DomainError(f"{label} : les adresses jetables ({domain}) ne sont pas acceptées.")
    return email

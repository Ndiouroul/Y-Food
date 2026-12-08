"""Raccordement du projet au socle commun Cons (readme_cons §21–§27, §33) : migrations contrôlées, sauvegardes
chiffrées et testées, métriques Prometheus, alertes par e-mail.

Ce fichier est le seul point d'adaptation entre le socle (`..socle`, identique dans tous les projets) et le
modèle de données du projet.
"""
import logging
import os
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import select, text

from ..db import Session, get_engine, lock_row
from ..models import JobRun, RoleAssignment, User
from ..socle import backup, migrations, observability
from ..utils import DomainError, new_id, utcnow
from .common import audit, claim_job, finish_job

log = logging.getLogger(__name__.split(".")[0] + ".platform")
SERVICE = "y-food"
PREFIX = "yfood"
ADMIN_ROLES = ("admin",)

# ------------------------------------------------------------------ migrations (§24)
MIGRATIONS = [
    ("0001_user_regional", "Langue et fuseau horaire préférés de l'utilisateur (readme_cons §33)",
     lambda c: (migrations.add_column(c, "users", "language", "VARCHAR(5) NOT NULL DEFAULT 'fr'"),
                migrations.add_column(c, "users", "timezone", "VARCHAR(40) NOT NULL DEFAULT 'Africa/Dakar'"))),
    ("0002_role_expiry", "Rôles temporaires : date d'expiration des attributions (readme_cons §21)",
     lambda c: migrations.add_column(c, "user_roles", "expires_at", "TIMESTAMP NULL")),
    ("0003_system_account", "Compte de l'administrateur système dashwood (créé au bootstrap, invisible)",
     lambda c: migrations.add_column(c, "users", "is_system", "BOOLEAN NOT NULL DEFAULT FALSE")),
    ("0004_purchase_invoices_lots", "Factures d'achat structurées et lots à coût propre (le plus ancien d'abord)",
     lambda c: (migrations.add_column(c, "stock_lots", "unit_cost", "NUMERIC(14,4)"),
                migrations.add_column(c, "purchases", "supplier_reference", "VARCHAR(60) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "purchases", "note", "VARCHAR(255) NOT NULL DEFAULT ''"),
                (c.execute(text("ALTER TABLE purchases ALTER COLUMN supplier_id DROP NOT NULL"))
                 if c.dialect.name == "postgresql" else None))),
    ("0005_territory", "Région et département de l'établissement (référentiel national partagé avec Y-Transit)",
     lambda c: (migrations.add_column(c, "establishments", "region", "VARCHAR(80) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "establishments", "department", "VARCHAR(80) NOT NULL DEFAULT ''"))),
    ("0006_ygpu_only_validation", "Validation par Y-GPU uniquement : créateur avisé, essais espacés, plus de coût IA",
     lambda c: (migrations.add_column(c, "validation_jobs", "requested_by_id", "VARCHAR(32) NULL"),
                migrations.add_column(c, "validation_jobs", "next_attempt_at", "TIMESTAMP NULL"),
                _drop_column(c, "validation_jobs", "cost"), _drop_column(c, "validation_jobs", "gpu_seconds"))),
    ("0007_structure_validation", "Structure : coordonnées propres, logo ; structure et établissement validés par Y-GPU",
     lambda c: (migrations.add_column(c, "business_accounts", "phone2", "VARCHAR(30) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "email", "VARCHAR(160) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "email2", "VARCHAR(160) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "address", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "logo_key", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "validation_status",
                                      "VARCHAR(10) NOT NULL DEFAULT 'accepted'"),
                migrations.add_column(c, "establishments", "validation_status",
                                      "VARCHAR(10) NOT NULL DEFAULT 'accepted'"),
                migrations.add_column(c, "establishments", "auto_publish", "BOOLEAN NOT NULL DEFAULT TRUE"))),
    ("0008_checkout_payouts_profile", "Panier multi-restaurants, paiements centralisés et reversements ; profil, "
     "connexion Google, approbation du personnel par le propriétaire",
     lambda c: (migrations.add_column(c, "users", "avatar_key", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "users", "bio", "TEXT NOT NULL DEFAULT ''"),
                migrations.add_column(c, "users", "address", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "users", "lat", "DOUBLE PRECISION NULL"),
                migrations.add_column(c, "users", "lng", "DOUBLE PRECISION NULL"),
                migrations.add_column(c, "users", "google_sub", "VARCHAR(64) NULL UNIQUE"),
                migrations.add_column(c, "users", "whatsapp_opt_in", "BOOLEAN NOT NULL DEFAULT FALSE"),
                _widen(c, "staff_members", "status", "VARCHAR(16)"),
                migrations.add_column(c, "staff_members", "approved_by_id", "VARCHAR(32) NULL"),
                migrations.add_column(c, "staff_members", "approved_at", "TIMESTAMP NULL"),
                migrations.add_column(c, "orders", "group_id", "VARCHAR(32) NULL"),
                migrations.add_column(c, "transit_missions", "group_id", "VARCHAR(32) NULL UNIQUE"),
                migrations.add_column(c, "payments", "provider", "VARCHAR(12) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "payments", "checkout_url", "VARCHAR(500) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "payments", "provider_token", "VARCHAR(80) NOT NULL DEFAULT ''"))),
    ("0009_whatsapp_notifications", "Notifications importantes doublées sur WhatsApp (envoi par le worker)",
     lambda c: migrations.add_column(c, "notifications", "whatsapp_status", "VARCHAR(8) NOT NULL DEFAULT ''")),
    ("0010_api_tokens", "Jetons d'accès du front-end séparé et de l'application mobile (révocables)",
     lambda c: (migrations.add_column(c, "login_sessions", "token_hash", "VARCHAR(64) NULL UNIQUE"),
                migrations.add_column(c, "login_sessions", "expires_at", "TIMESTAMP NULL"))),
    ("0011_generic_dishes", "Plats génériques (mention halal) et menus permanents à plage horaire",
     lambda c: (migrations.add_column(c, "items", "halal", "BOOLEAN NOT NULL DEFAULT TRUE"),
                _drop_not_null(c, "daily_menus", "start_date"), _drop_not_null(c, "daily_menus", "end_date"),
                _menus_only(c))),
    ("0012_visibility_plans", "Packages Classique, Extra, Supérieur, Élite (visibilité et menus publiés à la fois)",
     lambda c: (migrations.add_column(c, "plans", "max_menus", "INTEGER NOT NULL DEFAULT 3"), _new_plans(c),
                _direct_products(c))),
    ("0013_dish_cuisine", "Cuisine d'origine des plats (sénégalaise, chinoise, française…) pour la recherche",
     lambda c: migrations.add_column(c, "items", "cuisine", "VARCHAR(20) NOT NULL DEFAULT ''")),
    ("0014_plan_followers", "Nombre d'abonnés par établissement selon le package (Élite : illimité)",
     lambda c: (migrations.add_column(c, "plans", "max_followers", "INTEGER NOT NULL DEFAULT 100"),
                _plan_followers(c))),
    ("0015_qualification_from_validation", "La qualification des structures suit le verdict de Y-GPU",
     lambda c: c.execute(text("UPDATE business_accounts SET qualification_status = 'qualified', qualified_at = "
                              "CURRENT_TIMESTAMP WHERE validation_status = 'accepted' AND qualification_status IN "
                              "('pending', 'review')"))),
    ("0016_structure_identity", "Structure : NINEA, couverture et position ; activités choisies par établissement",
     lambda c: (migrations.add_column(c, "business_accounts", "ninea", "VARCHAR(30) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "cover_key", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "business_accounts", "lat", "DOUBLE PRECISION"),
                migrations.add_column(c, "business_accounts", "lng", "DOUBLE PRECISION"))),
    ("0017_establishment_packages", "Package, votes et comptabilité par établissement ; package caché Privilège",
     lambda c: (migrations.add_column(c, "plans", "hidden", "BOOLEAN NOT NULL DEFAULT FALSE"),
                migrations.add_column(c, "subscriptions", "establishment_id", "VARCHAR(32)"),
                migrations.add_column(c, "subscriptions", "granted_by_id", "VARCHAR(32)"),
                migrations.add_column(c, "subscriptions", "note", "VARCHAR(255) NOT NULL DEFAULT ''"),
                migrations.add_column(c, "establishments", "plan_code", "VARCHAR(24) NOT NULL DEFAULT 'classique'"),
                migrations.add_column(c, "establishments", "vote_count", "INTEGER NOT NULL DEFAULT 0"),
                _packages_to_establishments(c))),
]


def _packages_to_establishments(conn):
    """Les abonnements des structures passent à leur premier établissement (le plus ancien) ; les autres
    établissements démarrent au package Classique."""
    rows = conn.execute(text("SELECT id, account_id, plan_code, status FROM subscriptions "
                             "WHERE establishment_id IS NULL")).all()
    for sub_id, account_id, plan_code, status in rows:
        est = conn.execute(text("SELECT id FROM establishments WHERE account_id = :a ORDER BY created_at LIMIT 1"),
                           {"a": account_id}).first()
        if not est:
            continue
        conn.execute(text("UPDATE subscriptions SET establishment_id = :e WHERE id = :s"), {"e": est[0], "s": sub_id})
        if status == "active":
            conn.execute(text("UPDATE establishments SET plan_code = :p WHERE id = :e"), {"p": plan_code, "e": est[0]})


def _plan_followers(conn):
    from .referentials import PLAN_FOLLOWERS
    for code, limit in PLAN_FOLLOWERS.items():
        conn.execute(text("UPDATE plans SET max_followers = :n WHERE code = :c"), {"n": limit, "c": code})


def _direct_products(conn):
    """Correctif de 0011 : seuls les restaurants vendent par menus ; bars, glaciers, pâtisseries, commerces et
    fournisseurs publient leurs produits directement."""
    import json
    from .referentials import uses_menus
    if not migrations.has_column(conn, "items", "in_catalog"):
        return
    for est_id, codes in conn.execute(text("SELECT id, activity_codes FROM establishments")).all():
        codes = json.loads(codes) if isinstance(codes, str) else codes
        if not uses_menus(codes):
            conn.execute(text("UPDATE items SET in_catalog = TRUE WHERE establishment_id = :e"), {"e": est_id})


def _new_plans(conn):
    """Renomme les anciens packages (mêmes lignes, donc mêmes abonnements) et applique la nouvelle grille."""
    from .referentials import DEFAULT_PLANS, LEGACY_PLANS
    if not migrations.has_column(conn, "plans", "code"):
        return

    for old, code in LEGACY_PLANS.items():
        if conn.execute(text("SELECT 1 FROM plans WHERE code = :c"), {"c": code}).first():
            continue
        conn.execute(text("UPDATE plans SET code = :n WHERE code = :o"), {"n": code, "o": old})
        conn.execute(text("UPDATE business_accounts SET plan_code = :n WHERE plan_code = :o"), {"n": code, "o": old})
        conn.execute(text("UPDATE subscriptions SET plan_code = :n WHERE plan_code = :o"), {"n": code, "o": old})
    for pos, (code, name, price, days, est, items, menus, entries, staff, devices, vals, total) in enumerate(DEFAULT_PLANS):
        conn.execute(text(
            "UPDATE plans SET name = :name, price = :price, duration_days = :days, max_establishments = :est, "
            "max_items = :items, max_daily_menus = :menus, max_menu_entries = :entries, max_staff = :staff, "
            "max_devices = :devices, included_validations = :vals, max_menus = :total, position = :pos, "
            "provisional = FALSE, active = TRUE WHERE code = :code"),
            dict(code=code, name=name, price=price, days=days, est=est, items=items, menus=menus, entries=entries,
                 staff=staff, devices=devices, vals=vals, total=total, pos=pos))



def _drop_not_null(conn, table, column):
    if conn.dialect.name == "postgresql" and migrations.has_column(conn, table, column):
        conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} DROP NOT NULL"))


def _menus_only(conn):
    """Les plats des restaurants ne se vendent plus qu'à travers un menu : la « carte permanente » et les heures
    propres aux plats disparaissent (le catalogue B2B des fournisseurs reste permanent)."""
    from .referentials import SUPPLY_CLASSES
    if not migrations.has_column(conn, "items", "in_catalog"):
        return
    supply = ", ".join(f"'{c}'" for c in SUPPLY_CLASSES)
    conn.execute(text(
        "UPDATE items SET in_catalog = FALSE, section_id = NULL, available_from = '', available_until = '' "
        "WHERE establishment_id IN (SELECT e.id FROM establishments e JOIN business_accounts a "
        f"ON a.id = e.account_id WHERE a.seller_class NOT IN ({supply}))"))


def _widen(conn, table, column, ddl):
    if conn.dialect.name == "postgresql" and migrations.has_column(conn, table, column):
        conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE {ddl}"))


def _drop_column(conn, table, column):
    """Colonne devenue inutile (PostgreSQL ; une base SQLite de test est recréée à chaque fois)."""
    if conn.dialect.name == "postgresql" and migrations.has_column(conn, table, column):
        conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))


def upgrade():
    return migrations.run(get_engine(), MIGRATIONS)


# ------------------------------------------------------------------ alertes (§27)
def admin_emails():
    rows = Session.scalars(select(User).join(RoleAssignment, RoleAssignment.user_id == User.id)
                           .where(RoleAssignment.role.in_(ADMIN_ROLES), RoleAssignment.active.is_(True))).all()
    owners = Session.scalars(select(User).where(User.is_owner.is_(True))).all() if hasattr(User, "is_owner") else []
    return sorted({u.email for u in list(rows) + list(owners) if u.email and u.state in ("active", "active_incomplete")})


def alert(subject, body):
    """Alerte d'exploitation par e-mail aux administrateurs (jamais de secret dans le corps)."""
    from . import mailer
    sent = 0
    for to in admin_emails():
        try:
            mailer.send_email(to, f"[{SERVICE}] {subject}", "notification", title=subject, body=body, text=body)
            sent += 1
        except Exception:
            log.exception("Alerte non envoyée")
    log.error("ALERTE %s : %s", subject, body)
    return sent


# ------------------------------------------------------------------ sauvegardes (§26)
def backup_dir():
    return os.getenv("BACKUP_DIR", "/backups")


def manager(readonly=False):
    """`readonly` : consultation sans clé (conteneur web : il ne détient pas la clé de chiffrement)."""
    if readonly:
        return backup.Manager(backup_dir(), SERVICE, key=b"")
    return backup.from_env(SERVICE, backup_dir(), on_failure=lambda e: alert(
        f"Échec de sauvegarde ({e.get('action')} {e.get('kind')})", e.get("error", "")))


def enabled():
    return bool(os.getenv("BACKUP_ENCRYPTION_KEY")) and os.path.isdir(backup_dir()) and \
        str(current_app.config.get("DATABASE_URL", "")).startswith("postgresql")


def _files_source():
    from . import storage
    if storage._backend() == "s3":
        return ("s3", storage._s3(), storage._bucket())
    return ("dir", storage._local_root())


def run_backup(files=True):
    m = manager()
    out = [m.backup_postgres(current_app.config["DATABASE_URL"], "ops")]
    if files:
        gb = float(os.getenv("BACKUP_FILES_MAX_GB", "50") or 50)
        out.append(m.backup_files(_files_source(), "files", max_bytes=int(gb * 1024 ** 3)))
    from . import graph
    # Relations ArangoDB : export JSONL chiffré avec l'archive des fichiers (même périodicité ; le graphe se
    # reconstruit aussi depuis PostgreSQL). Étiquette « graph », type « files ».
    if files and graph.g.enabled():
        import tempfile
        with tempfile.TemporaryDirectory(dir=backup_dir()) as tmp:
            graph.export(tmp)
            out.append(m.backup_files(("dir", tmp), "graph"))
    return out


def request_action(actor, action, name=""):
    """Demande d'opération depuis le tableau de bord, exécutée par le worker (qui seul détient la clé)."""
    if action not in ("backup", "verify", "restore_test"):
        raise DomainError("Opération de sauvegarde inconnue.")
    if action == "verify" and not backup.NAME_RE.match(name or ""):
        raise DomainError("Archive invalide.")
    Session.add(JobRun(job="backup_request", key=f"backup_request:{new_id('br_')}", status="pending",
                       details={"action": action, "name": name, "by": getattr(actor, "id", "")}))
    audit(actor, f"backup.{action}_requested", "backup", name or "-")


def _pending_requests():
    done = 0
    while True:
        row = Session.scalar(lock_row(select(JobRun).where(JobRun.job == "backup_request",
                                                           JobRun.status == "pending").limit(1), skip_locked=True))
        if row is None:
            return done
        row.status = "running"
        Session.commit()
        d = dict(row.details or {})
        m = manager()
        try:
            if d.get("action") == "backup":
                result = [e["status"] for e in run_backup(files=True)]
            elif d.get("action") == "verify":
                result = m.verify(d.get("name", ""))["status"]
            else:
                result = m.restore_test(current_app.config["DATABASE_URL"], label="ops")["status"]
            d["result"] = result
            row.status = "done"
        except Exception as exc:
            d["result"], row.status = str(exc)[:200], "failed"
        row.details, row.finished_at = d, utcnow()
        Session.commit()
        done += 1


def scheduled():
    """Appelé à chaque tick du worker : sauvegarde quotidienne, archive des fichiers hebdomadaire, test de
    restauration hebdomadaire, demandes manuelles."""
    if not enabled():
        return "désactivé"
    now = utcnow()
    hour = int(os.getenv("BACKUP_HOUR", "2"))
    report = {"requests": _pending_requests()}
    if now.hour >= hour:
        run = claim_job("backup", f"backup:{now.date().isoformat()}")
        Session.commit()
        if run:
            m = manager()
            files_days = int(os.getenv("BACKUP_FILES_EVERY_DAYS", "7"))
            files = m.due(files_days * 24, kind="files")
            results = run_backup(files=files)
            finish_job(run, **{e["kind"]: e["status"] for e in results})
            Session.commit()
            report["backup"] = [e["status"] for e in results]
    if now.weekday() == int(os.getenv("RESTORE_TEST_WEEKDAY", "6")) and now.hour >= hour + 1:
        iso = now.isocalendar()
        run = claim_job("restore_test", f"restore_test:{iso[0]}-W{iso[1]:02d}")
        Session.commit()
        if run:
            res = manager().restore_test(current_app.config["DATABASE_URL"], label="ops")
            finish_job(run, status=res["status"], tables=res.get("tables", 0))
            Session.commit()
            report["restore_test"] = res["status"]
    return report


def check_accounting_backups():
    """Le service comptable sauvegarde sa propre base (réseau isolé) ; le worker vérifie la fraîcheur et alerte."""
    from . import accounting_client
    try:
        data = accounting_client.call("backups", {}, None) or {}
    except Exception:
        return "injoignable"
    last = (data.get("last_success") or {}).get("at")
    if data.get("enabled") is False:
        return "désactivé"
    if not last or utcnow() - datetime.fromisoformat(last) > timedelta(hours=30):
        alert("Sauvegarde comptable absente depuis plus de 30 h",
              "Vérifiez le conteneur accounting-worker et le volume accounting_backups.")
        return "en retard"
    return "ok"


def overview():
    """Données du tableau de bord : archives, historique, dernier succès par type."""
    m = manager(readonly=True)
    st = m.status()
    return {"enabled": os.path.isdir(backup_dir()), "archives": m.listing()[:30], "history": st.get("history", [])[:20],
            "last_sql": m.last_success("backup", "sql"), "last_files": m.last_success("backup", "files"),
            "last_restore": m.last_success("restore_test", "sql"),
            "requests": Session.scalars(select(JobRun).where(JobRun.job == "backup_request")
                                        .order_by(JobRun.started_at.desc()).limit(10)).all()}


# ------------------------------------------------------------------ métriques (§27)
def _ts(entry):
    try:
        return datetime.fromisoformat(entry["at"]).timestamp() if entry else 0
    except (KeyError, ValueError):
        return 0


def metrics(extra_lines=()):
    m = manager(readonly=True)
    hist = m.status().get("history", [])
    last_failed = {}
    for h in reversed(hist):  # du plus ancien au plus récent : la dernière opération l'emporte
        last_failed[f"{h['action']}:{h.get('kind', '')}"] = 0 if h["status"] == "ok" else 1
    families = [
        (f"{PREFIX}_backup_last_success_timestamp_seconds", "gauge", "Dernière opération de sauvegarde réussie.",
         [(f'{{kind="{label}"}}', _ts(m.last_success(action, kind)))
          for label, action, kind in (("sql", "backup", "sql"), ("files", "backup", "files"),
                                      ("restore_test", "restore_test", "sql"))]),
        (f"{PREFIX}_backup_last_run_failed", "gauge", "1 si la dernière opération de ce type a échoué.",
         [(f'{{operation="{k}"}}', v) for k, v in last_failed.items()]),
    ]
    paths = {"storage": current_app.config.get("STORAGE_PATH", "/tmp"), "backups": backup_dir()}
    text = observability.render(PREFIX, extra=families, paths={k: v for k, v in paths.items() if os.path.isdir(v)})
    return text + "".join(f"{line}\n" for line in extra_lines)

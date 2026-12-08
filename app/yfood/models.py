"""Modèle de données opérationnel de Y-Food (README 3 §4 : PostgreSQL, source de vérité transactionnelle).

Conventions :
- identifiants texte préfixés, lisibles dans les journaux ;
- montants en Numeric(14, 2) FCFA, quantités en Numeric(14, 3) ;
- dates naïves en UTC ;
- aucune suppression des données métier : archivage, changement d'état ou mouvement compensatoire ;
- une commande conserve un instantané de ses articles, prix et options (README 1 §7.1).
Les tables de la comptabilité (service indépendant) sont dans ``accounting/models.py``.
"""
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base
from .utils import new_id, utcnow

MONEY = Numeric(14, 2)
QTY = Numeric(14, 3)
ZERO = Decimal("0")


def pk(prefix):
    return mapped_column(String(32), primary_key=True, default=lambda: new_id(prefix))


def created():
    return mapped_column(DateTime, default=utcnow, nullable=False)


def fk(target, nullable=True, index=True):
    return mapped_column(String(32), ForeignKey(target), nullable=nullable, index=index)


# =========================================================================== identité (Cons §4.1)
class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = pk("u_")
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    email_verified_at = mapped_column(DateTime, nullable=True)
    pseudo: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # pending_activation | active_incomplete | active | suspended | disabled | closed
    state: Mapped[str] = mapped_column(String(24), default="pending_activation", index=True)
    state_reason: Mapped[str] = mapped_column(Text, default="")
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    # Compte de l'administrateur système « dashwood » : créé au bootstrap, protégé, invisible (socle/sysaccount).
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    first_name: Mapped[str] = mapped_column(String(80), default="")
    last_name: Mapped[str] = mapped_column(String(80), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    language: Mapped[str] = mapped_column(String(5), default="fr")  # readme_cons §33 (migration 0001)
    timezone: Mapped[str] = mapped_column(String(40), default="Africa/Dakar")
    # Profil (complété au passage en professionnel) et connexion Google (identifiant « sub » du compte Google).
    avatar_key: Mapped[str] = mapped_column(String(255), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    address: Mapped[str] = mapped_column(String(255), default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    whatsapp_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at = created()
    last_seen_at = mapped_column(DateTime, nullable=True)

    roles = relationship("RoleAssignment", back_populates="user", foreign_keys="RoleAssignment.user_id",
                         lazy="selectin")

    @property
    def display_name(self):
        name = f"{self.first_name} {self.last_name}".strip()
        from .socle import sysaccount
        return sysaccount.display_name(self, name or self.pseudo or self.email.split("@")[0])


class ActivationToken(Base):
    __tablename__ = "account_tokens"
    id: Mapped[str] = pk("tok_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    purpose: Mapped[str] = mapped_column(String(16))  # activation | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at = mapped_column(DateTime, nullable=False)
    used_at = mapped_column(DateTime, nullable=True)
    created_at = created()


class UserPlace(Base):
    """Lieu de livraison enregistré par le client (« Chez moi », « Travail »…) : position prise sur place avec la
    localisation du téléphone, réutilisable pour se faire livrer là-bas sans y être."""
    __tablename__ = "user_places"
    id: Mapped[str] = pk("plc_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    label: Mapped[str] = mapped_column(String(40))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    landmark: Mapped[str] = mapped_column(String(200), default="")
    created_at = created()


class LoginSession(Base):
    """Appareils connectés (Cons §4.1) : chaque connexion est révocable par l'utilisateur."""
    __tablename__ = "login_sessions"
    id: Mapped[str] = pk("ses_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(200), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    # Jeton « Bearer » du front-end et de l'application mobile (empreinte seulement ; vide = session web).
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    expires_at = mapped_column(DateTime, nullable=True)
    created_at = created()
    last_seen_at = mapped_column(DateTime, default=utcnow)
    revoked_at = mapped_column(DateTime, nullable=True)


class RoleAssignment(Base):
    """Rôle d'exploitation de la plateforme (admin, moderator, accountant, support) — global."""
    __tablename__ = "user_roles"
    id: Mapped[str] = pk("ra_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    # admin | moderator | accountant | support
    role: Mapped[str] = mapped_column(String(24))
    scope_type: Mapped[str] = mapped_column(String(12), default="global")  # global | department | commune
    scope_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at = mapped_column(DateTime, nullable=True)  # rôle temporaire (readme_cons §21, migration 0002)
    granted_by_id: Mapped[str | None] = fk("users.id")
    created_at = created()
    user = relationship("User", back_populates="roles", foreign_keys=[user_id])



# =========================================================================== paramètres et référentiels
class SettingsVersion(Base):
    """Paramètres de la plateforme versionnés (seuils de validation IA, tarifs IA, délais) — README 1 §6.2."""
    __tablename__ = "settings_versions"
    id: Mapped[str] = pk("set_")
    version: Mapped[int] = mapped_column(Integer, unique=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(255), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_by_id: Mapped[str | None] = fk("users.id")
    created_at = created()


class ActivityType(Base):
    """Types d'activité alimentaire administrables (README 1 §2)."""
    __tablename__ = "activity_types"
    id: Mapped[str] = pk("act_")
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    # restauration | commerce | production | fourniture
    family: Mapped[str] = mapped_column(String(20), default="restauration")
    allowed_kinds: Mapped[list] = mapped_column(JSON, default=list)  # natures d'articles compatibles
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class FoodCategory(Base):
    """Catégories alimentaires des articles (taxonomie administrable, mots-clés pour le contrôle de cohérence)."""
    __tablename__ = "food_categories"
    id: Mapped[str] = pk("fcat_")
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))  # prepared | beverage | bakery | raw | grocery
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Plan(Base):
    """Package d'abonnement (README 1 §11). Grille provisoire tant qu'elle n'est pas confirmée."""
    __tablename__ = "plans"
    id: Mapped[str] = pk("plan_")
    code: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    price: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    duration_days: Mapped[int] = mapped_column(Integer, default=30)
    max_establishments: Mapped[int] = mapped_column(Integer, default=1)
    max_items: Mapped[int] = mapped_column(Integer, default=20)  # plats génériques publiés
    max_daily_menus: Mapped[int] = mapped_column(Integer, default=1)  # menus publiés simultanément
    max_menu_entries: Mapped[int] = mapped_column(Integer, default=10)  # plats par menu
    max_menus: Mapped[int] = mapped_column(Integer, default=3)  # menus créés (publiés ou non)
    max_followers: Mapped[int] = mapped_column(Integer, default=100)  # abonnés par établissement (0 = illimité)
    max_staff: Mapped[int] = mapped_column(Integer, default=3)
    max_devices: Mapped[int] = mapped_column(Integer, default=1)
    included_validations: Mapped[int] = mapped_column(Integer, default=0)
    provisional: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)  # rang de visibilité : plus haut = affiché d'abord
    # Package caché : jamais proposé ni souscrit ; seul l'administrateur système « dashwood » l'accorde.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)


# =========================================================================== comptes professionnels (README 1 §5)
class BusinessAccount(Base):
    __tablename__ = "business_accounts"
    id: Mapped[str] = pk("acc_")
    owner_user_id: Mapped[str] = fk("users.id", nullable=False)
    name: Mapped[str] = mapped_column(String(160))
    # establishment | commerce | producer | supplier | wholesaler | distributor
    seller_class: Mapped[str] = mapped_column(String(16))
    activity_codes: Mapped[list] = mapped_column(JSON, default=list)
    legal_id: Mapped[str] = mapped_column(String(60), default="")  # registre de commerce (RCCM), facultatif
    ninea: Mapped[str] = mapped_column(String(30), default="")  # NINEA, facultatif
    phone: Mapped[str] = mapped_column(String(30), default="")
    # Identité de la structure seulement (le type d'activité se choisit par établissement) : nom, logo,
    # couverture, adresse, position, téléphone, email, NINEA, registre de commerce.
    cover_key: Mapped[str] = mapped_column(String(255), default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Coordonnées propres à la structure (séparées de celles de la personne) : logo, adresse, contacts.
    phone2: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(160), default="")
    email2: Mapped[str] = mapped_column(String(160), default="")
    address: Mapped[str] = mapped_column(String(255), default="")
    logo_key: Mapped[str] = mapped_column(String(255), default="")
    # Verdict de Y-GPU sur la structure (socle/autoreview) : pending | accepted | rejected | review
    validation_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    # pending | qualified | review | rejected | suspended
    qualification_status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    qualification_note: Mapped[str] = mapped_column(Text, default="")
    qualified_by_id: Mapped[str | None] = fk("users.id")
    qualified_at = mapped_column(DateTime, nullable=True)
    plan_code: Mapped[str] = mapped_column(String(24), default="classique")
    created_at = created()
    owner = relationship("User", foreign_keys=[owner_user_id])
    establishments = relationship("Establishment", back_populates="account", order_by="Establishment.name")


class Subscription(Base):
    """Package d'un établissement (chaque établissement a le sien, sa gestion et sa comptabilité propres)."""
    __tablename__ = "subscriptions"
    id: Mapped[str] = pk("sub_")
    account_id: Mapped[str] = fk("business_accounts.id", nullable=False)
    establishment_id: Mapped[str | None] = fk("establishments.id")
    granted_by_id: Mapped[str | None] = fk("users.id")  # package accordé (sans paiement) par « dashwood »
    note: Mapped[str] = mapped_column(String(255), default="")
    plan_code: Mapped[str] = mapped_column(String(24))
    price: Mapped[Decimal] = mapped_column(MONEY)
    # pending_payment | active | expired | cancelled | replaced
    status: Mapped[str] = mapped_column(String(16), default="pending_payment", index=True)
    start_at = mapped_column(DateTime, nullable=True)
    end_at = mapped_column(DateTime, nullable=True, index=True)
    payment_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at = created()


# =========================================================================== établissements (README 1 §3, README 2 §4)
class Establishment(Base):
    __tablename__ = "establishments"
    id: Mapped[str] = pk("est_")
    account_id: Mapped[str] = fk("business_accounts.id", nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    activity_codes: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text, default="")
    specialties: Mapped[str] = mapped_column(String(255), default="")
    address: Mapped[str] = mapped_column(String(255), default="")
    region: Mapped[str] = mapped_column(String(80), default="")  # référentiel socle/senegal.py (Y-Transit)
    department: Mapped[str] = mapped_column(String(80), default="")
    commune_code: Mapped[str] = mapped_column(String(20), default="")  # référentiel Y-Transit
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    whatsapp: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(160), default="")
    show_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    # {"0": [["08:00","22:00"]], ...} (0 = lundi) — ouverture ; prise de commande séparée
    opening_hours: Mapped[dict] = mapped_column(JSON, default=dict)
    ordering_hours: Mapped[dict] = mapped_column(JSON, default=dict)
    dine_in: Mapped[bool] = mapped_column(Boolean, default=False)
    pickup: Mapped[bool] = mapped_column(Boolean, default=True)
    delivery: Mapped[bool] = mapped_column(Boolean, default=False)
    delivery_radius_km: Mapped[float] = mapped_column(Float, default=5)
    delivery_communes: Mapped[list] = mapped_column(JSON, default=list)
    access_instructions: Mapped[str] = mapped_column(String(500), default="")
    pickup_contact_name: Mapped[str] = mapped_column(String(120), default="")
    pickup_contact_phone: Mapped[str] = mapped_column(String(30), default="")
    # min_order, prep_minutes, reservation_ttl_min, proposal_ttl_min, payment_modes[], prepay_online,
    # service_fee, auto_decrement, conditions (texte)
    order_rules: Mapped[dict] = mapped_column(JSON, default=dict)
    wave_number: Mapped[str] = mapped_column(String(30), default="")
    orange_money_number: Mapped[str] = mapped_column(String(30), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft | published | suspended
    # Verdict de Y-GPU (socle/autoreview) : pending | accepted | rejected | review. L'établissement n'est publié
    # qu'une fois accepté ; il l'est alors automatiquement s'il est complet et que le titulaire le souhaite.
    validation_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    auto_publish: Mapped[bool] = mapped_column(Boolean, default=True)
    # none | closed | temporarily_unavailable | orders_suspended
    override: Mapped[str] = mapped_column(String(24), default="none")
    override_note: Mapped[str] = mapped_column(String(255), default="")
    hidden_by_capacity: Mapped[bool] = mapped_column(Boolean, default=False)
    logo_key: Mapped[str] = mapped_column(String(255), default="")
    cover_key: Mapped[str] = mapped_column(String(255), default="")
    accent: Mapped[str] = mapped_column(String(7), default="#e8590c")
    rating_avg: Mapped[float] = mapped_column(Float, default=0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    # Package de l'établissement (et non de la structure) : capacités et rang de visibilité.
    plan_code: Mapped[str] = mapped_column(String(24), default="classique")
    # Votes des clients (un par compte) : échelle de 0 à 9 étoiles relative au plus voté.
    vote_count: Mapped[int] = mapped_column(Integer, default=0, index=True)
    published_at = mapped_column(DateTime, nullable=True)
    created_at = created()
    account = relationship("BusinessAccount", back_populates="establishments")


class Workstation(Base):
    """Poste de travail configurable (README 1 §8) : permissions action par action."""
    __tablename__ = "workstations"
    __table_args__ = (UniqueConstraint("establishment_id", "code"),)
    id: Mapped[str] = pk("ws_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(80))
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    standard: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at = created()


class StaffMember(Base):
    __tablename__ = "staff_members"
    __table_args__ = (UniqueConstraint("establishment_id", "user_id"),)
    id: Mapped[str] = pk("stf_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    user_id: Mapped[str] = fk("users.id", nullable=False)
    # pending_approval (ajouté par un gérant, en attente du propriétaire) | active | disabled
    status: Mapped[str] = mapped_column(String(16), default="active")
    invited_by_id: Mapped[str | None] = fk("users.id")
    approved_by_id: Mapped[str | None] = fk("users.id")
    approved_at = mapped_column(DateTime, nullable=True)
    created_at = created()
    user = relationship("User", foreign_keys=[user_id], lazy="selectin")
    posts = relationship("StaffPost", primaryjoin="and_(StaffPost.member_id == StaffMember.id, "
                         "StaffPost.removed_at.is_(None))", viewonly=True, lazy="selectin")


class StaffPost(Base):
    """Affectation d'un poste à un membre — l'historique est conservé (removed_at)."""
    __tablename__ = "staff_posts"
    id: Mapped[str] = pk("sp_")
    member_id: Mapped[str] = fk("staff_members.id", nullable=False)
    workstation_id: Mapped[str] = fk("workstations.id", nullable=False)
    assigned_by_id: Mapped[str | None] = fk("users.id")
    assigned_at = created()
    removed_at = mapped_column(DateTime, nullable=True)
    workstation = relationship("Workstation", lazy="selectin")


# =========================================================================== catalogue (README 1 §4)
class MenuSection(Base):
    __tablename__ = "menu_sections"
    id: Mapped[str] = pk("sec_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    name: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Item(Base):
    """Fiche alimentaire. Le contenu publié est l'instantané validé (``public``) : une nouvelle version n'est
    jamais publiée sans sa propre validation (README 2 §6)."""
    __tablename__ = "items"
    id: Mapped[str] = pk("itm_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    section_id: Mapped[str | None] = fk("menu_sections.id")
    category_code: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(16), default="prepared")  # prepared | beverage | bakery | raw | grocery
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    # unit | portion | weight | volume | lot | package
    sale_unit: Mapped[str] = mapped_column(String(12), default="portion")
    unit_label: Mapped[str] = mapped_column(String(40), default="")
    price: Mapped[Decimal] = mapped_column(MONEY)
    quantity_available: Mapped[Decimal | None] = mapped_column(QTY, nullable=True)
    # available | limited | sold_out | unavailable | hidden | archived
    availability: Mapped[str] = mapped_column(String(14), default="available", index=True)
    available_from: Mapped[str] = mapped_column(String(5), default="")  # HH:MM
    available_until: Mapped[str] = mapped_column(String(5), default="")
    available_days: Mapped[list] = mapped_column(JSON, default=list)  # [] = tous les jours
    prep_minutes: Mapped[int] = mapped_column(Integer, default=0)
    ingredients: Mapped[str] = mapped_column(Text, default="")
    cuisine: Mapped[str] = mapped_column(String(20), default="", index=True)  # referentials.CUISINES
    halal: Mapped[bool] = mapped_column(Boolean, default=True)  # False : porc, alcool ou autre élément non halal
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    storage_info: Mapped[str] = mapped_column(String(255), default="")
    origin: Mapped[str] = mapped_column(String(120), default="")  # déclarée par le vendeur
    images: Mapped[list] = mapped_column(JSON, default=list)
    in_catalog: Mapped[bool] = mapped_column(Boolean, default=True)  # carte permanente
    min_order_qty: Mapped[Decimal | None] = mapped_column(QTY, nullable=True)
    volume_prices: Mapped[list] = mapped_column(JSON, default=list)  # [{"min_qty": "10", "price": "900"}]
    packaging: Mapped[str] = mapped_column(String(120), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    # draft | pending | accepted | rejected | review
    validation_status: Mapped[str] = mapped_column(String(10), default="draft", index=True)
    validated_version: Mapped[int] = mapped_column(Integer, default=0)
    public: Mapped[dict] = mapped_column(JSON, default=dict)  # instantané validé affiché aux clients
    capacity_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at = created()
    updated_at = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    option_groups = relationship("OptionGroup", order_by="OptionGroup.position", lazy="selectin")


class ItemChange(Base):
    """Historique des modifications (prix, disponibilité, contenu) — README 1 §13."""
    __tablename__ = "item_changes"
    id: Mapped[str] = pk("ich_")
    item_id: Mapped[str] = fk("items.id", nullable=False)
    field: Mapped[str] = mapped_column(String(30))
    before: Mapped[str] = mapped_column(Text, default="")
    after: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at = created()


class OptionGroup(Base):
    __tablename__ = "option_groups"
    id: Mapped[str] = pk("opg_")
    item_id: Mapped[str] = fk("items.id", nullable=False)
    name: Mapped[str] = mapped_column(String(80))
    min_choices: Mapped[int] = mapped_column(Integer, default=0)
    max_choices: Mapped[int] = mapped_column(Integer, default=1)
    position: Mapped[int] = mapped_column(Integer, default=0)
    options = relationship("Option", order_by="Option.position", lazy="selectin")


class Option(Base):
    __tablename__ = "options"
    id: Mapped[str] = pk("opt_")
    group_id: Mapped[str] = fk("option_groups.id", nullable=False)
    name: Mapped[str] = mapped_column(String(80))
    price_delta: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class DailyMenu(Base):
    """Menu d'un établissement (petit-déjeuner, déjeuner, dîner, menu du jour…) : une sélection de plats génériques,
    disponible chaque jour dans sa plage horaire (vide = toute la journée) et, facultativement, entre deux dates."""
    __tablename__ = "daily_menus"
    id: Mapped[str] = pk("dmn_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    title: Mapped[str] = mapped_column(String(120))
    start_date = mapped_column(Date, nullable=True)  # None = sans date de début
    end_date = mapped_column(Date, nullable=True)  # None = permanent
    publish_at = mapped_column(DateTime, nullable=True)  # publication programmée (UTC)
    available_from: Mapped[str] = mapped_column(String(5), default="")
    available_until: Mapped[str] = mapped_column(String(5), default="")
    # draft | scheduled | published | expired | archived
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[str | None] = fk("users.id")
    created_at = created()
    entries = relationship("DailyMenuEntry", order_by="DailyMenuEntry.position", lazy="selectin")


class DailyMenuEntry(Base):
    __tablename__ = "daily_menu_entries"
    __table_args__ = (UniqueConstraint("menu_id", "item_id"),)
    id: Mapped[str] = pk("dme_")
    menu_id: Mapped[str] = fk("daily_menus.id", nullable=False)
    item_id: Mapped[str] = fk("items.id", nullable=False)
    price: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    quantity_limit: Mapped[Decimal | None] = mapped_column(QTY, nullable=True)
    sold: Mapped[Decimal] = mapped_column(QTY, default=ZERO)
    sold_out: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    item = relationship("Item", lazy="selectin")


# =========================================================================== validation IA (README 1 §6, README 2 §6)
class ValidationJob(Base):
    __tablename__ = "validation_jobs"
    id: Mapped[str] = pk("val_")
    item_id: Mapped[str] = fk("items.id", nullable=False)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    account_id: Mapped[str] = mapped_column(String(32), index=True)
    item_version: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[str] = mapped_column(String(40), unique=True)
    # queued | running | done | failed | stale
    status: Mapped[str] = mapped_column(String(8), default="queued", index=True)
    engine: Mapped[str] = mapped_column(String(16), default="")
    model_version: Mapped[str] = mapped_column(String(40), default="")
    decision: Mapped[str] = mapped_column(String(8), default="")  # accept | reject | review
    requested_by_id: Mapped[str | None] = fk("users.id")  # créateur de la version, avisé du résultat
    next_attempt_at = mapped_column(DateTime, nullable=True, index=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(255), default="")
    reviewed_by_id: Mapped[str | None] = fk("users.id")
    review_decision: Mapped[str] = mapped_column(String(8), default="")
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_at = mapped_column(DateTime, nullable=True)
    created_at = created()
    finished_at = mapped_column(DateTime, nullable=True)
    item = relationship("Item", lazy="selectin")




# =========================================================================== commandes (README 1 §7, README 2 §8–9)
class Checkout(Base):
    """Panier validé par le client : une commande par restaurant, un seul paiement (plats + livraison + service)
    et, en livraison, une seule mission Y-Transit avec un point de collecte par restaurant."""
    __tablename__ = "checkouts"
    id: Mapped[str] = pk("chk_")
    number: Mapped[str] = mapped_column(String(24), unique=True)
    customer_user_id: Mapped[str | None] = fk("users.id")
    customer_name: Mapped[str] = mapped_column(String(120))
    customer_phone: Mapped[str] = mapped_column(String(30))
    customer_email: Mapped[str] = mapped_column(String(160), default="")
    tracking_hash: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(10))  # delivery | pickup | dine_in
    delivery_address: Mapped[dict] = mapped_column(JSON, default=dict)
    quote: Mapped[dict] = mapped_column(JSON, default=dict)  # distance, durée, arrêts, détail du tarif Y-Transit
    items_total: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    service_fee: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    delivery_fee: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    total: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    # unpaid | pending | paid | partially_refunded | refunded
    payment_status: Mapped[str] = mapped_column(String(20), default="unpaid", index=True)
    # placed | cancelled | completed
    status: Mapped[str] = mapped_column(String(12), default="placed", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at = created()
    updated_at = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    orders = relationship("Order", order_by="Order.created_at", lazy="selectin", viewonly=True)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = pk("ord_")
    number: Mapped[str] = mapped_column(String(24), unique=True)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    group_id: Mapped[str | None] = fk("checkouts.id")  # panier multi-restaurants : un paiement, une livraison
    customer_user_id: Mapped[str | None] = fk("users.id")
    customer_name: Mapped[str] = mapped_column(String(120))
    customer_phone: Mapped[str] = mapped_column(String(30))
    customer_email: Mapped[str] = mapped_column(String(160), default="")
    tracking_hash: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(10))  # dine_in | pickup | delivery
    table_label: Mapped[str] = mapped_column(String(30), default="")
    status: Mapped[str] = mapped_column(String(32), default="created", index=True)
    status_before_incident: Mapped[str] = mapped_column(String(32), default="")
    subtotal: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    discount: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    delivery_fee: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    service_fee: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    total: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    payment_mode: Mapped[str] = mapped_column(String(12))  # online | at_counter | on_pickup | on_delivery
    # unpaid | pending | paid | partially_refunded | refunded | collected_by_transit
    payment_status: Mapped[str] = mapped_column(String(20), default="unpaid", index=True)
    amount_paid: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    amount_refunded: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    delivery_address: Mapped[dict] = mapped_column(JSON, default=dict)
    notes: Mapped[str] = mapped_column(String(500), default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(40), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    confirmed_version: Mapped[int] = mapped_column(Integer, default=0)
    confirmed_by_id: Mapped[str | None] = fk("users.id")
    cook_id: Mapped[str | None] = fk("users.id")
    sale_recorded: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at = mapped_column(DateTime, nullable=True)
    check_started_at = mapped_column(DateTime, nullable=True)
    confirmed_at = mapped_column(DateTime, nullable=True)
    prep_started_at = mapped_column(DateTime, nullable=True)
    prep_completed_at = mapped_column(DateTime, nullable=True)
    completed_at = mapped_column(DateTime, nullable=True)
    promised_at = mapped_column(DateTime, nullable=True)
    cancel_reason: Mapped[str] = mapped_column(String(255), default="")
    reject_reason: Mapped[str] = mapped_column(String(255), default="")
    incident_reason: Mapped[str] = mapped_column(String(255), default="")
    created_at = created()
    updated_at = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    establishment = relationship("Establishment", lazy="selectin")
    lines = relationship("OrderLine", order_by="OrderLine.position", lazy="selectin")


class OrderLine(Base):
    __tablename__ = "order_lines"
    id: Mapped[str] = pk("oln_")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    item_id: Mapped[str | None] = fk("items.id")
    menu_entry_id: Mapped[str | None] = fk("daily_menu_entries.id")
    name: Mapped[str] = mapped_column(String(160))
    unit_label: Mapped[str] = mapped_column(String(40), default="")
    unit_price: Mapped[Decimal] = mapped_column(MONEY)  # prix de base + options
    options: Mapped[list] = mapped_column(JSON, default=list)
    quantity: Mapped[Decimal] = mapped_column(QTY)
    line_total: Mapped[Decimal] = mapped_column(MONEY)
    notes: Mapped[str] = mapped_column(String(255), default="")
    # pending | confirmed | unavailable | removed | added
    status: Mapped[str] = mapped_column(String(12), default="pending")
    prepared: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)


class OrderEvent(Base):
    """Transition horodatée : état précédent, nouvel état, acteur, poste, motif, corrélation (README 2 §9)."""
    __tablename__ = "order_events"
    id: Mapped[str] = pk("oev_")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    from_status: Mapped[str] = mapped_column(String(32), default="")
    to_status: Mapped[str] = mapped_column(String(32))
    actor_type: Mapped[str] = mapped_column(String(10))  # customer | staff | system | transit | device
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    workstation: Mapped[str] = mapped_column(String(30), default="")
    reason: Mapped[str] = mapped_column(String(255), default="")
    correlation_id: Mapped[str] = mapped_column(String(40), default="")
    created_at = created()


class OrderProposal(Base):
    """Modification proposée par la caisse : acceptée par le client avant tout changement (README 1 §7.2)."""
    __tablename__ = "order_proposals"
    id: Mapped[str] = pk("opr_")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    changes: Mapped[list] = mapped_column(JSON, default=list)
    previous_total: Mapped[Decimal] = mapped_column(MONEY)
    new_total: Mapped[Decimal] = mapped_column(MONEY)
    message: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | accepted | declined | expired
    expires_at = mapped_column(DateTime, nullable=False)
    created_by_id: Mapped[str | None] = fk("users.id")
    responded_at = mapped_column(DateTime, nullable=True)
    created_at = created()


class QuantityHold(Base):
    """Réservation temporaire de quantité (README 2 §5.3) : confirmée à la caisse, libérée sinon."""
    __tablename__ = "quantity_holds"
    id: Mapped[str] = pk("hld_")
    item_id: Mapped[str] = fk("items.id", nullable=False)
    menu_entry_id: Mapped[str | None] = fk("daily_menu_entries.id")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    quantity: Mapped[Decimal] = mapped_column(QTY)
    status: Mapped[str] = mapped_column(String(10), default="held", index=True)  # held | committed | released
    expires_at = mapped_column(DateTime, nullable=False, index=True)
    created_at = created()


class Handoff(Base):
    """Transfert de responsabilité : au serveur, au client (retrait) ou au livreur Y-Transit (README 1 §7.4)."""
    __tablename__ = "handoffs"
    id: Mapped[str] = pk("hof_")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    kind: Mapped[str] = mapped_column(String(10))  # service | pickup | transit
    staff_user_id: Mapped[str | None] = fk("users.id")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at = created()


class TransitMission(Base):
    """Demande de livraison Y-Transit. Une seule mission par commande ; clé d'idempotence stable (README 4 §9)."""
    __tablename__ = "transit_missions"
    id: Mapped[str] = pk("trm_")
    # Commande « de tête » ; pour un panier multi-restaurants, la mission couvre toutes les commandes du panier.
    order_id: Mapped[str] = mapped_column(String(32), ForeignKey("orders.id"), unique=True)
    group_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("checkouts.id"), unique=True, nullable=True)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    # pending | requested | searching_courier | courier_assigned | courier_arriving | at_pickup | picked_up |
    # in_transit | at_destination | delivered | delivery_failed | cancelled | incident | failed_to_request
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    external_id: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    external_number: Mapped[str] = mapped_column(String(30), default="")
    fee: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    cod_amount: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    pickup_code: Mapped[str] = mapped_column(String(12), default="")
    delivery_code: Mapped[str] = mapped_column(String(12), default="")
    courier: Mapped[dict] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(255), default="")
    next_attempt_at = mapped_column(DateTime, nullable=True, index=True)
    requested_at = mapped_column(DateTime, nullable=True)
    accepted_at = mapped_column(DateTime, nullable=True)
    assigned_at = mapped_column(DateTime, nullable=True)
    picked_up_at = mapped_column(DateTime, nullable=True)
    delivered_at = mapped_column(DateTime, nullable=True)
    last_status_at = mapped_column(DateTime, nullable=True)
    last_reconciled_at = mapped_column(DateTime, nullable=True)
    cod_remitted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at = created()


class TransitEvent(Base):
    """Événement reçu de Y-Transit : authentifié, dédupliqué, enregistré (README 4 §9.2)."""
    __tablename__ = "transit_events"
    id: Mapped[str] = pk("tev_")
    event_id: Mapped[str] = mapped_column(String(64), unique=True)
    mission_id: Mapped[str | None] = fk("transit_missions.id")
    external_id: Mapped[str] = mapped_column(String(40), default="")
    event_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="")
    source: Mapped[str] = mapped_column(String(10), default="webhook")  # webhook | reconcile | request
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(255), default="")
    received_at = created()


# =========================================================================== paiements (README 2 §11)
class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[str] = pk("pay_")
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    purpose: Mapped[str] = mapped_column(String(14))  # checkout | order | subscription
    purpose_id: Mapped[str] = mapped_column(String(48), index=True)
    establishment_id: Mapped[str | None] = fk("establishments.id")
    account_id: Mapped[str | None] = fk("business_accounts.id")
    payer_user_id: Mapped[str | None] = fk("users.id")
    # wave | orange_money | cash | card | cod
    method: Mapped[str] = mapped_column(String(14))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    # pending | confirmed | failed | cancelled | refunded | partially_refunded
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    provider_reference: Mapped[str | None] = mapped_column(String(60), unique=True, nullable=True)
    confirmation_source: Mapped[str] = mapped_column(String(12), default="")  # webhook | staff | transit
    # Fournisseur de paiement centralisé (services/paygate.py) : simulated | paydunya ; lien de paiement et jeton.
    provider: Mapped[str] = mapped_column(String(12), default="")
    checkout_url: Mapped[str] = mapped_column(String(500), default="")
    provider_token: Mapped[str] = mapped_column(String(80), default="")
    recorded_by_id: Mapped[str | None] = fk("users.id")
    confirmed_by_id: Mapped[str | None] = fk("users.id")
    confirmed_at = mapped_column(DateTime, nullable=True)
    refunded_amount: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at = created()


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[str] = pk("rfd_")
    payment_id: Mapped[str] = fk("payments.id", nullable=False)
    key: Mapped[str] = mapped_column(String(80), unique=True)  # idempotence
    amount: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(String(255))
    after_sale: Mapped[bool] = mapped_column(Boolean, default=False)
    actor_id: Mapped[str | None] = fk("users.id")
    created_at = created()


# =========================================================================== qualité (README 1 §12)
class Settlement(Base):
    """Répartition d'une commande terminée (paiements centralisés) : part du restaurant et part de Y-Transit,
    chacune diminuée de la commission de la plateforme. Une seule ligne par (commande, bénéficiaire)."""
    __tablename__ = "settlements"
    __table_args__ = (UniqueConstraint("order_id", "beneficiary_type"),)
    id: Mapped[str] = pk("stl_")
    order_id: Mapped[str] = fk("orders.id", nullable=False)
    group_id: Mapped[str | None] = fk("checkouts.id")
    beneficiary_type: Mapped[str] = mapped_column(String(14))  # establishment | ytransit
    beneficiary_id: Mapped[str] = mapped_column(String(32), index=True)
    gross: Mapped[Decimal] = mapped_column(MONEY)
    commission: Mapped[Decimal] = mapped_column(MONEY)
    net: Mapped[Decimal] = mapped_column(MONEY)
    payout_id: Mapped[str | None] = fk("payouts.id")
    created_at = created()


class Payout(Base):
    """Reversement groupé (une fois par période) au restaurant ou à Y-Transit, via le fournisseur de paiement."""
    __tablename__ = "payouts"
    id: Mapped[str] = pk("po_")
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    beneficiary_type: Mapped[str] = mapped_column(String(14))
    beneficiary_id: Mapped[str] = mapped_column(String(32), index=True)
    method: Mapped[str] = mapped_column(String(14), default="")  # wave | orange_money | bank
    account: Mapped[str] = mapped_column(String(40), default="")  # numéro de reversement
    gross: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    commission: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    amount: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    # pending | processing | paid | failed | on_hold (numéro de reversement manquant)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    provider_reference: Mapped[str] = mapped_column(String(80), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(255), default="")
    created_at = created()
    paid_at = mapped_column(DateTime, nullable=True)


class Rating(Base):
    """Avis client : l'établissement et la préparation sont notés séparément de la livraison Y-Transit."""
    __tablename__ = "ratings"
    id: Mapped[str] = pk("rat_")
    order_id: Mapped[str] = mapped_column(String(32), ForeignKey("orders.id"), unique=True)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    score: Mapped[int] = mapped_column(Integer)  # établissement / préparation 1..5
    accuracy: Mapped[int | None] = mapped_column(Integer, nullable=True)  # fiabilité des disponibilités
    delivery_score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # transmis à Y-Transit, non imputé
    comment: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(10), default="published")  # published | hidden
    moderation_note: Mapped[str] = mapped_column(String(255), default="")
    created_at = created()


class EstablishmentVote(Base):
    """Vote d'un client pour un établissement : un seul par compte, retirable."""
    __tablename__ = "establishment_votes"
    __table_args__ = (UniqueConstraint("user_id", "establishment_id"),)
    id: Mapped[str] = pk("vot_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    created_at = created()


class Favorite(Base):
    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("user_id", "establishment_id"),)
    id: Mapped[str] = pk("fav_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    created_at = created()


class DailyStat(Base):
    __tablename__ = "daily_stats"
    __table_args__ = (UniqueConstraint("establishment_id", "day", "metric"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    day = mapped_column(Date, nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(24))  # page_view | item_view | favorite | order_created ...
    value: Mapped[int] = mapped_column(Integer, default=0)


# =========================================================================== stocks et approvisionnement (README 1 §9)
class Ingredient(Base):
    __tablename__ = "ingredients"
    __table_args__ = (UniqueConstraint("establishment_id", "name"),)
    id: Mapped[str] = pk("ing_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(6))  # g | kg | ml | l | unit
    stock: Mapped[Decimal] = mapped_column(QTY, default=ZERO)
    alert_threshold: Mapped[Decimal] = mapped_column(QTY, default=ZERO)
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=ZERO)  # coût moyen par unité
    track_lots: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at = created()


class StockLot(Base):
    __tablename__ = "stock_lots"
    id: Mapped[str] = pk("lot_")
    ingredient_id: Mapped[str] = fk("ingredients.id", nullable=False)
    code: Mapped[str] = mapped_column(String(40))
    expiry_date = mapped_column(Date, nullable=True, index=True)
    quantity_remaining: Mapped[Decimal] = mapped_column(QTY, default=ZERO)
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)  # coût propre du lot (achat)
    created_at = created()


class StockMovement(Base):
    """Mouvement de stock (le stock n'est jamais modifié sans mouvement). reference = idempotence."""
    __tablename__ = "stock_movements"
    id: Mapped[str] = pk("smv_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    ingredient_id: Mapped[str] = fk("ingredients.id", nullable=False)
    # purchase | entry | exit | consumption | loss | breakage | expired | inventory
    kind: Mapped[str] = mapped_column(String(12))
    quantity: Mapped[Decimal] = mapped_column(QTY)  # signé, dans l'unité de l'ingrédient
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=ZERO)
    lot_id: Mapped[str | None] = fk("stock_lots.id")
    reference: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    reason: Mapped[str] = mapped_column(String(255), default="")
    balance_after: Mapped[Decimal] = mapped_column(QTY, default=ZERO)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at = created()


class RecipeLine(Base):
    """Recette théorique : quantité d'ingrédient par unité vendue (README 1 §9)."""
    __tablename__ = "recipe_lines"
    __table_args__ = (UniqueConstraint("item_id", "ingredient_id"),)
    id: Mapped[str] = pk("rcp_")
    item_id: Mapped[str] = fk("items.id", nullable=False)
    ingredient_id: Mapped[str] = fk("ingredients.id", nullable=False)
    quantity: Mapped[Decimal] = mapped_column(QTY)
    unit: Mapped[str] = mapped_column(String(6))
    ingredient = relationship("Ingredient", lazy="selectin")


class InventoryCount(Base):
    __tablename__ = "inventory_counts"
    id: Mapped[str] = pk("inv_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft | validated
    note: Mapped[str] = mapped_column(String(255), default="")
    lines: Mapped[list] = mapped_column(JSON, default=list)  # [{ingredient_id, expected, counted}]
    created_by_id: Mapped[str | None] = fk("users.id")
    validated_by_id: Mapped[str | None] = fk("users.id")
    validated_at = mapped_column(DateTime, nullable=True)
    created_at = created()


class Supplier(Base):
    """Fournisseur de l'établissement : externe, ou établissement fournisseur inscrit sur Y-Food."""
    __tablename__ = "suppliers"
    id: Mapped[str] = pk("sup_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(30), default="")
    linked_establishment_id: Mapped[str | None] = fk("establishments.id")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at = created()


class Purchase(Base):
    __tablename__ = "purchases"
    id: Mapped[str] = pk("pur_")
    number: Mapped[str] = mapped_column(String(24), unique=True)
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    supplier_id: Mapped[str | None] = fk("suppliers.id")  # choisi sur la facture ; obligatoire à la réception
    supplier_reference: Mapped[str] = mapped_column(String(60), default="")
    note: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft | received | cancelled
    lines: Mapped[list] = mapped_column(JSON, default=list)  # [{ingredient_id, quantity, unit, unit_cost, lot, expiry}]
    total: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    method: Mapped[str] = mapped_column(String(14), default="")
    invoice_key: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[str | None] = fk("users.id")
    received_at = mapped_column(DateTime, nullable=True)
    created_at = created()
    supplier = relationship("Supplier", lazy="selectin")


class SupplyOrder(Base):
    """Commande entre professionnels (README 1 §5) : vendeur réel, conditions acceptées, historique des échanges."""
    __tablename__ = "supply_orders"
    id: Mapped[str] = pk("spo_")
    number: Mapped[str] = mapped_column(String(24), unique=True)
    buyer_establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    supplier_establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    # requested | accepted | rejected | shipped | received | cancelled
    status: Mapped[str] = mapped_column(String(10), default="requested", index=True)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # instantané : item, nom, unité, qté, prix, total
    terms: Mapped[dict] = mapped_column(JSON, default=dict)  # conditions du fournisseur acceptées par l'acheteur
    total: Mapped[Decimal] = mapped_column(MONEY, default=ZERO)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)  # règlement confirmé par le fournisseur
    payment_method: Mapped[str] = mapped_column(String(14), default="")
    payment_reference: Mapped[str] = mapped_column(String(60), default="")
    payment_sent_at = mapped_column(DateTime, nullable=True)  # règlement déclaré par l'acheteur
    stocked: Mapped[bool] = mapped_column(Boolean, default=False)
    reject_reason: Mapped[str] = mapped_column(String(255), default="")
    requested_by_id: Mapped[str | None] = fk("users.id")
    created_at = created()
    updated_at = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SupplyMessage(Base):
    __tablename__ = "supply_messages"
    id: Mapped[str] = pk("spm_")
    supply_order_id: Mapped[str] = fk("supply_orders.id", nullable=False)
    author_user_id: Mapped[str | None] = fk("users.id")
    side: Mapped[str] = mapped_column(String(8))  # buyer | supplier | system
    body: Mapped[str] = mapped_column(Text)
    created_at = created()


class Expense(Base):
    __tablename__ = "expenses"
    id: Mapped[str] = pk("exp_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    category: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    method: Mapped[str] = mapped_column(String(14))
    actor_id: Mapped[str | None] = fk("users.id")
    created_at = created()


# =========================================================================== gestion locale (readme_cons §5.1)
class LocalDevice(Base):
    __tablename__ = "local_devices"
    id: Mapped[str] = pk("dev_")
    establishment_id: Mapped[str] = fk("establishments.id", nullable=False)
    user_id: Mapped[str] = fk("users.id", nullable=False)
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | revoked
    last_sync_at = mapped_column(DateTime, nullable=True)
    created_at = created()


class SyncBatch(Base):
    __tablename__ = "sync_batches"
    id: Mapped[str] = pk("syn_")
    device_id: Mapped[str] = fk("local_devices.id", nullable=False)
    batch_key: Mapped[str] = mapped_column(String(100), unique=True)
    received: Mapped[int] = mapped_column(Integer, default=0)
    applied: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[list] = mapped_column(JSON, default=list)
    created_at = created()


class LocalOperation(Base):
    """Clé d'une opération locale déjà appliquée : un rejeu (même dans un autre lot) est sans effet."""
    __tablename__ = "local_operations"
    id: Mapped[str] = pk("lop_")
    key: Mapped[str] = mapped_column(String(100), unique=True)
    device_id: Mapped[str] = fk("local_devices.id", nullable=False)
    operation: Mapped[str] = mapped_column(String(30))
    created_at = created()


class ApiRequestLog(Base):
    """Journal des appels entrants machine (webhooks, appareils locaux, Workshop Cloud). Aucun corps sensible."""
    __tablename__ = "api_request_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(40), index=True)
    client: Mapped[str] = mapped_column(String(40), default="")
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(160))
    status_code: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at = created()


# =========================================================================== transverses
class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = pk("doc_")
    key: Mapped[str] = mapped_column(String(255), unique=True)
    kind: Mapped[str] = mapped_column(String(24))
    owner_type: Mapped[str] = mapped_column(String(24))
    owner_id: Mapped[str] = mapped_column(String(32), index=True)
    filename: Mapped[str] = mapped_column(String(160), default="")
    uploaded_by_id: Mapped[str | None] = fk("users.id")
    created_at = created()


class Counter(Base):
    __tablename__ = "document_counters"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = pk("ntf_")
    user_id: Mapped[str] = fk("users.id", nullable=False)
    category: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(255), default="")
    dedup_key: Mapped[str | None] = mapped_column(String(120), unique=True, nullable=True)
    read_at = mapped_column(DateTime, nullable=True)
    # Copie WhatsApp (envoyée par le worker, jamais pendant la requête) : "" | pending | sent | failed | skipped
    whatsapp_status: Mapped[str] = mapped_column(String(8), default="", index=True)
    created_at = created()


class AuditLog(Base):
    """Journal d'audit (§21.5) — jamais de secret ni de mot de passe."""
    __tablename__ = "audit_logs"
    id: Mapped[str] = pk("aud_")
    actor_type: Mapped[str] = mapped_column(String(12), default="user")
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    resource_type: Mapped[str] = mapped_column(String(30))
    resource_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    before: Mapped[dict] = mapped_column(JSON, default=dict)
    after: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(String(255), default="")
    correlation_id: Mapped[str] = mapped_column(String(40), default="")
    origin: Mapped[str] = mapped_column(String(80), default="")
    created_at = created()


class OutboxEvent(Base):
    """Transactional outbox : écrit dans la même transaction que l'opération métier (§18.7)."""
    __tablename__ = "outbox_events"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True)
    event_type: Mapped[str] = mapped_column(String(60), index=True)
    entity_id: Mapped[str] = mapped_column(String(32), default="")
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    occurred_at = created()


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[str] = pk("job_")
    job: Mapped[str] = mapped_column(String(60))
    key: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="running")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at = created()
    finished_at = mapped_column(DateTime, nullable=True)



Index("ix_orders_est_status", Order.establishment_id, Order.status)
Index("ix_orders_est_created", Order.establishment_id, Order.created_at)
Index("ix_items_est_avail", Item.establishment_id, Item.availability)
Index("ix_holds_item_status", QuantityHold.item_id, QuantityHold.status)
Index("ix_movements_ing_created", StockMovement.ingredient_id, StockMovement.created_at)
Index("ix_order_events_order", OrderEvent.order_id, OrderEvent.created_at)


# Validation par l'IA de tout élément créé ou modifié (socle/autoreview.py, services/reviews.py).
from .socle.autoreview import make_model as _make_ai_review  # noqa: E402
AIReview = _make_ai_review(Base)

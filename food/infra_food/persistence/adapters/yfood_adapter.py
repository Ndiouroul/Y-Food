import json
import uuid
from datetime import datetime
from exceptions.exceptions import DomainException
from infra_food.persistence.schema_food import ensure_food_schema


def _slugify(value: str) -> str:
    import re, unicodedata
    value = unicodedata.normalize('NFKD', value or '').encode('ascii', 'ignore').decode('ascii')
    value = re.sub(r'[^a-zA-Z0-9]+', '-', value).strip('-').lower()
    return value or 'etablissement'


class YFoodAdapter:
    def __init__(self, conn, executor):
        self.conn = conn
        self.executor = executor
        try:
            ensure_food_schema(conn, executor)
        except Exception as e:
            try:
                self.conn.rollback()
            except Exception:
                pass
            print(f"[yfood] schema init: {e}")

    def _rollback(self):
        try:
            self.conn.rollback()
        except Exception:
            pass

    # --- lookups ---
    def _get_establishment_type_id(self, type_name: str):
        row = self.executor.fetch_one(
            "SELECT id FROM establishment_types WHERE lower(code)=lower(%s) OR lower(label)=lower(%s) LIMIT 1",
            (type_name, type_name), self.conn
        )
        if row:
            return row['id']
        # fallback map common labels
        mapping = {
            'restaurant traditionnel': 'restaurant', 'fast-food / restauration rapide': 'fast_food',
            'vente de plats à emporter': 'restaurant', 'traiteur / événementiel': 'traiteur',
            'boulangerie / pâtisserie': 'boulangerie', 'café / salon de thé': 'cafe',
            'cantine / restauration collective': 'restaurant', 'épicerie / commerce alimentaire': 'commerce_alimentaire',
            'grossiste / fournisseur alimentaire': 'commerce_alimentaire', 'producteur / transformateur alimentaire': 'autre',
        }
        code = mapping.get((type_name or '').strip().lower())
        if code:
            row = self.executor.fetch_one("SELECT id FROM establishment_types WHERE code=%s LIMIT 1", (code,), self.conn)
            if row:
                return row['id']
        row = self.executor.fetch_one("SELECT id FROM establishment_types ORDER BY id LIMIT 1", None, self.conn)
        return row['id'] if row else 1

    def _get_product_type_id(self, category: str):
        name = (category or '').strip().lower()
        mapping = {
            'plat': 'plat', 'entrée': 'entree', 'entree': 'entree', 'accompagnement': 'accompagnement',
            'dessert': 'dessert', 'pâtisserie': 'patisserie', 'patisserie': 'patisserie',
            'jus': 'jus', 'boisson': 'boisson', 'cocktail': 'cocktail', 'menu': 'menu', 'menu du jour': 'menu',
        }
        code = mapping.get(name, 'plat')
        row = self.executor.fetch_one("SELECT id FROM product_types WHERE code=%s LIMIT 1", (code,), self.conn)
        if row:
            return row['id']
        row = self.executor.fetch_one("SELECT id FROM product_types WHERE lower(label)=lower(%s) LIMIT 1", (category,), self.conn)
        if row:
            return row['id']
        row = self.executor.fetch_one("SELECT id FROM product_types ORDER BY id LIMIT 1", None, self.conn)
        return row['id'] if row else 1

    def _get_status_id(self, code: str):
        row = self.executor.fetch_one("SELECT id, code, label FROM order_statuses WHERE code=%s LIMIT 1", (code,), self.conn)
        return row

    # --- Establishments ---
    def create_establishment(self, data):
        type_id = self._get_establishment_type_id(data.get('type'))
        slug = data.get('slug') or _slugify(data.get('name'))
        base = slug; n=2
        while self.get_establishment_by_slug(slug):
            slug = f"{base}-{n}"; n += 1
        q = """
        INSERT INTO establishments (name, establishment_type_id, description, phone, address, status, slug, city, delivery_enabled, pickup_enabled, onsite_enabled)
        VALUES (%s,%s,%s,%s,%s,'active',%s,%s,%s,%s,%s)
        """
        params = (
            data['name'], type_id, data.get('description'), data.get('phone'), data.get('address'),
            slug, data.get('city'), bool(data.get('delivery_enabled')), bool(data.get('pickup_enabled', True)), bool(data.get('onsite_enabled', True)),
        )
        try:
            self.executor.fetch(q, params, self.conn)
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur création établissement: {e}")
        return self.get_establishment_by_slug(slug)

    def list_establishments(self):
        try:
            rows = self.executor.fetch_all(
                """SELECT e.*, et.label as type_label, et.code as type_code
                   FROM establishments e
                   LEFT JOIN establishment_types et ON et.id = e.establishment_type_id
                   ORDER BY e.created_at DESC""",
                None, self.conn
            ) or []
            for r in rows:
                r['type'] = r.get('type_label') or r.get('type_code') or 'Établissement'
            return rows
        except Exception:
            self._rollback()
            return []

    def get_establishment(self, establishment_id):
        try:
            row = self.executor.fetch_one(
                """SELECT e.*, et.label as type_label, et.code as type_code
                   FROM establishments e
                   LEFT JOIN establishment_types et ON et.id = e.establishment_type_id
                   WHERE e.id::text = %s""",
                (str(establishment_id),), self.conn
            )
            if row:
                row['type'] = row.get('type_label') or row.get('type_code') or 'Établissement'
            return row
        except Exception:
            self._rollback()
            return None

    def get_establishment_by_slug(self, slug):
        if not slug:
            return None
        try:
            row = self.executor.fetch_one(
                """SELECT e.*, et.label as type_label, et.code as type_code
                   FROM establishments e
                   LEFT JOIN establishment_types et ON et.id = e.establishment_type_id
                   WHERE e.slug = %s""",
                (slug,), self.conn
            )
            if row:
                row['type'] = row.get('type_label') or row.get('type_code') or 'Établissement'
            return row
        except Exception:
            self._rollback()
            return None

    # --- Food items / catalog (mapped to products) ---
    def create_food_item(self, data):
        product_type_id = self._get_product_type_id(data.get('category'))
        q = """
        INSERT INTO products (establishment_id, product_type_id, name, description, base_price, currency, is_available, status, image_url)
        VALUES (%s::uuid,%s,%s,%s,%s,%s,%s,'active',%s)
        """
        params = (
            str(data['establishment_id']), product_type_id, data['name'], data.get('description'),
            float(data.get('price') or 0), data.get('currency') or 'XOF',
            (data.get('availability_status') or 'available') in ('available','limited'),
            data.get('image_url'),
        )
        try:
            self.executor.fetch(q, params, self.conn)
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur création article: {e}")
        row = self.executor.fetch_one(
            "SELECT * FROM products WHERE establishment_id=%s::uuid ORDER BY created_at DESC LIMIT 1",
            (str(data['establishment_id']),), self.conn
        )
        return self._normalize_product(row)

    def _normalize_product(self, row):
        if not row:
            return row
        row = dict(row)
        row['price'] = row.get('base_price')
        row['availability_status'] = 'available' if row.get('is_available') else 'sold_out'
        row['item_kind'] = row.get('item_kind') or 'catalog'
        row['category'] = row.get('category') or row.get('product_type_label') or 'Plat'
        row['prep_time_minutes'] = row.get('prep_time_minutes')
        return row

    def list_food_items(self, establishment_id, item_kind=None):
        try:
            rows = self.executor.fetch_all(
                """SELECT p.*, pt.label as product_type_label, pt.code as product_type_code
                   FROM products p
                   LEFT JOIN product_types pt ON pt.id = p.product_type_id
                   WHERE p.establishment_id = %s::uuid
                   ORDER BY p.created_at DESC""",
                (str(establishment_id),), self.conn
            ) or []
            return [self._normalize_product(r) for r in rows]
        except Exception:
            self._rollback()
            return []

    def update_food_item_availability(self, item_id, status, quantity=None):
        is_available = status in ('available','limited')
        try:
            self.executor.fetch("UPDATE products SET is_available=%s, updated_at=NOW() WHERE id=%s::uuid", (is_available, str(item_id)), self.conn)
            row = self.executor.fetch_one("SELECT p.*, pt.label as product_type_label FROM products p LEFT JOIN product_types pt ON pt.id=p.product_type_id WHERE p.id=%s::uuid", (str(item_id),), self.conn)
            return self._normalize_product(row)
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur mise à jour disponibilité: {e}")

    def get_food_item(self, item_id):
        try:
            row = self.executor.fetch_one("SELECT p.*, pt.label as product_type_label FROM products p LEFT JOIN product_types pt ON pt.id=p.product_type_id WHERE p.id=%s::uuid", (str(item_id),), self.conn)
            return self._normalize_product(row)
        except Exception:
            self._rollback()
            return None

    # --- Menus du jour (simple: uses products with no separate menu table in existing schema) ---
    def create_menu_day(self, data):
        # No dedicated menus_day table in existing schema; return a virtual response
        return {'id': None, 'title': data.get('title'), 'menu_date': str(data.get('menu_date')), 'status': data.get('status','draft'), 'note': 'Menu enregistré (mode simplifié).'}

    def add_item_to_menu(self, menu_id, food_item_id):
        return True

    def list_menus_day(self, establishment_id):
        return []

    # --- Orders ---
    def _status_code_for(self, status_id):
        row = self.executor.fetch_one("SELECT code FROM order_statuses WHERE id=%s", (status_id,), self.conn)
        return row['code'] if row else None

    def _status_id_for(self, code):
        row = self._get_status_id(code)
        if not row:
            raise DomainException(f"Statut inconnu: {code}")
        return row['id']

    def create_order(self, data, lines):
        user_id = data.get('user_id')
        if not user_id:
            raise DomainException("Vous devez être connecté pour passer commande.")
        status_id = self._status_id_for('pending')
        order_number = f"YF-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        total = float(data.get('total_amount') or 0)
        q = """
        INSERT INTO orders (order_number, user_id, establishment_id, status_id, subtotal, delivery_fee, total, currency, delivery_address, notes)
        VALUES (%s,%s,%s::uuid,%s,%s,0,%s,%s,%s,%s)
        """
        params = (
            order_number, user_id, str(data['establishment_id']), status_id,
            total, total, data.get('currency','XOF'), data.get('customer_address'), data.get('notes')
        )
        try:
            self.executor.fetch(q, params, self.conn)
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur création commande: {e}")
        order = self.executor.fetch_one("SELECT * FROM orders WHERE order_number=%s", (order_number,), self.conn)
        for line in lines:
            try:
                self.executor.fetch(
                    """INSERT INTO order_items (order_id, product_id, product_name_snapshot, unit_price_snapshot, quantity, subtotal)
                         VALUES (%s::uuid,%s::uuid,%s,%s,%s,%s)""",
                    (str(order['id']), str(line['food_item_id']) if line.get('food_item_id') else None,
                     line['item_name'], float(line.get('unit_price') or 0), int(float(line.get('quantity') or 1)), float(line.get('line_total') or 0)),
                    self.conn,
                )
            except Exception:
                self._rollback()
                raise
        # history
        try:
            self.executor.fetch(
                "INSERT INTO order_status_history (order_id, status_id, changed_by, note) VALUES (%s::uuid,%s,%s,%s)",
                (str(order['id']), status_id, user_id, 'Commande créée'),
                self.conn,
            )
        except Exception:
            self._rollback()
        return self.get_order(order['id'])

    def get_order(self, order_id):
        try:
            order = self.executor.fetch_one(
                """SELECT o.*, os.code as status, os.label as status_label
                   FROM orders o LEFT JOIN order_statuses os ON os.id=o.status_id
                   WHERE o.id::text=%s""",
                (str(order_id),), self.conn
            )
            if not order:
                return None
            order = dict(order)
            order['reception_mode'] = 'delivery' if order.get('delivery_address') else 'pickup'
            order['total_amount'] = order.get('total')
            lines = self.executor.fetch_all("SELECT * FROM order_items WHERE order_id=%s::uuid ORDER BY id", (str(order_id),), self.conn) or []
            order['lines'] = [dict(l, item_name=l.get('product_name_snapshot'), line_total=l.get('subtotal')) for l in lines]
            history = self.executor.fetch_all(
                """SELECT h.*, os.code as new_status FROM order_status_history h LEFT JOIN order_statuses os ON os.id=h.status_id WHERE h.order_id=%s::uuid ORDER BY h.changed_at""",
                (str(order_id),), self.conn
            ) or []
            order['history'] = [dict(h) for h in history]
            return order
        except Exception:
            self._rollback()
            return None

    def list_orders(self, establishment_id=None):
        try:
            if establishment_id:
                rows = self.executor.fetch_all(
                    """SELECT o.*, os.code as status, os.label as status_label
                       FROM orders o LEFT JOIN order_statuses os ON os.id=o.status_id
                       WHERE o.establishment_id=%s::uuid ORDER BY o.created_at DESC LIMIT 200""",
                    (str(establishment_id),), self.conn
                ) or []
            else:
                rows = self.executor.fetch_all(
                    """SELECT o.*, os.code as status, os.label as status_label
                       FROM orders o LEFT JOIN order_statuses os ON os.id=o.status_id
                       ORDER BY o.created_at DESC LIMIT 200""",
                    None, self.conn
                ) or []
            out = []
            for o in rows:
                o = dict(o)
                o['reception_mode'] = 'delivery' if o.get('delivery_address') else 'pickup'
                o['total_amount'] = o.get('total')
                out.append(o)
            return out
        except Exception:
            self._rollback()
            return []

    def add_order_history(self, order_id, previous_status, new_status, actor_name, actor_role, reason=None):
        # kept for compatibility; real history uses status_id
        try:
            status_id = self._status_id_for(new_status)
        except Exception:
            return
        try:
            self.executor.fetch(
                "INSERT INTO order_status_history (order_id, status_id, changed_by, note) VALUES (%s::uuid,%s,%s,%s)",
                (str(order_id), status_id, actor_name, reason),
                self.conn,
            )
        except Exception:
            self._rollback()

    def update_order_status(self, order_id, new_status, actor_name='system', actor_role='system', reason=None):
        order = self.get_order(order_id)
        if not order:
            raise DomainException("Commande introuvable.")
        prev = order.get('status')
        # map friendly names to real codes
        alias = {
            'received': 'pending', 'availability_check': 'pending', 'confirmed': 'confirmed',
            'in_preparation': 'preparing', 'preparation_completed': 'ready', 'ready_for_pickup': 'ready',
            'served': 'delivered', 'handoff_to_transit': 'ready', 'delivering': 'delivering',
            'delivered': 'delivered', 'cancelled': 'cancelled', 'rejected': 'cancelled',
        }
        code = alias.get(new_status, new_status)
        status_row = self._get_status_id(code)
        if not status_row:
            raise DomainException(f"Statut inconnu: {new_status}")
        try:
            self.executor.fetch("UPDATE orders SET status_id=%s, updated_at=NOW() WHERE id=%s::uuid", (status_row['id'], str(order_id)), self.conn)
            self.executor.fetch(
                "INSERT INTO order_status_history (order_id, status_id, changed_by, note) VALUES (%s::uuid,%s,%s,%s)",
                (str(order_id), status_row['id'], actor_name, reason or f"{prev} -> {code}"),
                self.conn,
            )
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur mise à jour statut: {e}")
        return self.get_order(order_id)

    # --- Delivery missions (Y-Transit) ---
    def create_delivery_mission(self, order_id, pickup_address, dropoff_address, payload):
        key = f"yfood-order-{order_id}"
        try:
            existing = self.executor.fetch_one("SELECT * FROM delivery_missions WHERE idempotency_key=%s", (key,), self.conn)
        except Exception:
            self._rollback()
            existing = None
        if existing:
            return dict(existing)
        try:
            self.executor.fetch(
                """INSERT INTO delivery_missions (order_id,idempotency_key,status,pickup_address,dropoff_address,payload)
                     VALUES (%s::uuid,%s,'requested',%s,%s,%s::jsonb)""",
                (str(order_id), key, pickup_address, dropoff_address, json.dumps(payload)),
                self.conn,
            )
        except Exception as e:
            self._rollback()
            raise DomainException(f"Erreur création mission livraison: {e}")
        row = self.executor.fetch_one("SELECT * FROM delivery_missions WHERE idempotency_key=%s", (key,), self.conn)
        return dict(row) if row else None

    def update_delivery_mission_status(self, idempotency_key, status, event=None, external_mission_id=None):
        try:
            mission = self.executor.fetch_one("SELECT * FROM delivery_missions WHERE idempotency_key=%s", (idempotency_key,), self.conn)
        except Exception:
            self._rollback()
            return None
        if not mission:
            return None
        try:
            self.executor.fetch(
                """UPDATE delivery_missions SET status=%s, external_mission_id=COALESCE(%s, external_mission_id), last_event=%s::jsonb, updated_at=NOW() WHERE idempotency_key=%s""",
                (status, external_mission_id, json.dumps(event or {}), idempotency_key),
                self.conn,
            )
        except Exception:
            self._rollback()
            return None
        row = self.executor.fetch_one("SELECT * FROM delivery_missions WHERE idempotency_key=%s", (idempotency_key,), self.conn)
        return dict(row) if row else None

    def get_delivery_mission_for_order(self, order_id):
        try:
            row = self.executor.fetch_one("SELECT * FROM delivery_missions WHERE order_id=%s::uuid ORDER BY id DESC LIMIT 1", (str(order_id),), self.conn)
            return dict(row) if row else None
        except Exception:
            self._rollback()
            return None

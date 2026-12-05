import re
import unicodedata
from flask import jsonify, request, render_template, session
from exceptions.exceptions import DomainException


def _slugify(value: str) -> str:
    value = unicodedata.normalize('NFKD', value or '').encode('ascii', 'ignore').decode('ascii')
    value = re.sub(r'[^a-zA-Z0-9]+', '-', value).strip('-').lower()
    return value or 'etablissement'


class YFoodController:
    def __init__(self, adapter):
        self.adapter = adapter

    # ---------- Pages ----------
    def establishments_page(self):
        establishments = self.adapter.list_establishments()
        return render_template('yfood/establishments.html', establishments=establishments)

    def establishment_public_page(self, slug):
        est = self.adapter.get_establishment_by_slug(slug)
        if not est:
            return render_template('password/token_error.html', title='Établissement introuvable', message="Cette page d'établissement n'existe pas."), 404
        items = self.adapter.list_food_items(est['id'])
        menus = self.adapter.list_menus_day(est['id'])
        catalog = [i for i in items if i.get('item_kind') == 'catalog']
        menu_items = [i for i in items if i.get('item_kind') == 'menu_day']
        return render_template('yfood/establishment_public.html', establishment=est, catalog=catalog, menu_items=menu_items, menus=menus)

    def orders_page(self):
        establishment_id = request.args.get('establishment_id') or None
        orders = self.adapter.list_orders(establishment_id)
        establishments = self.adapter.list_establishments()
        return render_template('yfood/orders.html', orders=orders, establishments=establishments, selected_establishment_id=establishment_id)

    # ---------- API Establishments ----------
    def api_create_establishment(self):
        data = request.get_json(silent=True) or request.form.to_dict()
        name = (data.get('name') or '').strip()
        type_ = (data.get('type') or '').strip()
        if not name or not type_:
            return jsonify({'success': False, 'message': "Nom et type d'établissement sont obligatoires."}), 400
        slug = (data.get('slug') or '').strip() or _slugify(name)
        # ensure unique slug
        base = slug
        n = 2
        while self.adapter.get_establishment_by_slug(slug):
            slug = f"{base}-{n}"; n += 1
        payload = {
            'owner_matricule': session.get('user_matricule'),
            'name': name, 'slug': slug, 'type': type_,
            'description': (data.get('description') or '').strip(),
            'address': (data.get('address') or '').strip(),
            'city': (data.get('city') or '').strip(),
            'phone': (data.get('phone') or '').strip(),
            'delivery_enabled': str(data.get('delivery_enabled')).lower() in ('1','true','on','yes'),
            'pickup_enabled': str(data.get('pickup_enabled', 'true')).lower() in ('1','true','on','yes'),
            'onsite_enabled': str(data.get('onsite_enabled', 'true')).lower() in ('1','true','on','yes'),
        }
        est = self.adapter.create_establishment(payload)
        return jsonify({'success': True, 'establishment': est, 'message': 'Établissement créé.'})

    def api_list_establishments(self):
        return jsonify({'success': True, 'establishments': self.adapter.list_establishments()})

    # ---------- API Food items ----------
    def api_create_food_item(self, establishment_id):
        data = request.get_json(silent=True) or request.form.to_dict()
        name = (data.get('name') or '').strip()
        category = (data.get('category') or '').strip()
        if not name or not category:
            return jsonify({'success': False, 'message': 'Nom et catégorie sont obligatoires.'}), 400
        payload = {
            'establishment_id': establishment_id,
            'name': name,
            'description': (data.get('description') or '').strip(),
            'category': category,
            'item_kind': data.get('item_kind') or 'catalog',
            'sale_type': data.get('sale_type') or 'portion',
            'price': float(data.get('price') or 0),
            'currency': data.get('currency') or 'XOF',
            'quantity_available': data.get('quantity_available') or None,
            'availability_status': data.get('availability_status') or 'available',
            'prep_time_minutes': data.get('prep_time_minutes') or None,
            'image_url': (data.get('image_url') or '').strip() or None,
            'options': data.get('options') or [],
            'ingredients': data.get('ingredients') or [],
            'allergens': data.get('allergens') or [],
            'validation_status': 'pending_review',
        }
        item = self.adapter.create_food_item(payload)
        return jsonify({'success': True, 'item': item, 'message': "Article créé (en attente de validation)."})

    def api_list_food_items(self, establishment_id):
        item_kind = request.args.get('item_kind')
        return jsonify({'success': True, 'items': self.adapter.list_food_items(establishment_id, item_kind)})

    def api_update_item_availability(self, item_id):
        data = request.get_json(silent=True) or request.form.to_dict()
        status = data.get('availability_status')
        if status not in ('available','limited','sold_out','temporarily_unavailable','hidden'):
            return jsonify({'success': False, 'message': 'Statut de disponibilité invalide.'}), 400
        qty = data.get('quantity_available')
        item = self.adapter.update_food_item_availability(item_id, status, qty)
        return jsonify({'success': True, 'item': item})

    # ---------- API Menus ----------
    def api_create_menu_day(self, establishment_id):
        data = request.get_json(silent=True) or request.form.to_dict()
        title = (data.get('title') or '').strip()
        menu_date = data.get('menu_date')
        if not title or not menu_date:
            return jsonify({'success': False, 'message': 'Titre et date du menu sont obligatoires.'}), 400
        menu = self.adapter.create_menu_day({
            'establishment_id': establishment_id,
            'title': title,
            'menu_date': menu_date,
            'start_time': data.get('start_time') or None,
            'end_time': data.get('end_time') or None,
            'status': data.get('status') or 'draft',
        })
        return jsonify({'success': True, 'menu': menu})

    def api_list_menus(self, establishment_id):
        return jsonify({'success': True, 'menus': self.adapter.list_menus_day(establishment_id)})

    def api_add_menu_item(self, menu_id):
        data = request.get_json(silent=True) or request.form.to_dict()
        food_item_id = data.get('food_item_id')
        if not food_item_id:
            return jsonify({'success': False, 'message': 'food_item_id requis.'}), 400
        self.adapter.add_item_to_menu(menu_id, int(food_item_id))
        return jsonify({'success': True, 'message': 'Article ajouté au menu.'})

    # ---------- API Orders ----------
    def api_create_order(self):
        data = request.get_json(silent=True) or {}
        establishment_id = data.get('establishment_id')
        reception_mode = data.get('reception_mode')
        lines = data.get('lines') or []
        if not establishment_id or reception_mode not in ('onsite','pickup','delivery'):
            return jsonify({'success': False, 'message': 'Établissement et mode de réception valides requis.'}), 400
        if not lines:
            return jsonify({'success': False, 'message': 'La commande doit contenir au moins un article.'}), 400
        norm_lines = []
        total = 0
        for l in lines:
            qty = float(l.get('quantity') or 1)
            price = float(l.get('unit_price') or 0)
            line_total = round(qty * price, 2)
            total += line_total
            norm_lines.append({
                'food_item_id': l.get('food_item_id'),
                'item_name': l.get('item_name') or 'Article',
                'unit_price': price,
                'quantity': qty,
                'options': l.get('options') or [],
                'line_total': line_total,
            })
        try:
            order = self.adapter.create_order({
            'establishment_id': establishment_id,
            'user_id': session.get('user_matricule'),
            'customer_name': (data.get('customer_name') or '').strip(),
            'customer_phone': (data.get('customer_phone') or '').strip(),
            'customer_address': (data.get('customer_address') or '').strip(),
            'reception_mode': reception_mode,
            'total_amount': round(total, 2),
            'currency': data.get('currency') or 'XOF',
            'notes': (data.get('notes') or '').strip(),
        }, norm_lines)
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)}), 400
        except Exception as e:
            return jsonify({'success': False, 'message': f"Erreur création commande: {e}"}), 400
        return jsonify({'success': True, 'order': order, 'message': 'Commande créée (reçue).'})

    def api_get_order(self, order_id):
        order = self.adapter.get_order(order_id)
        if not order:
            return jsonify({'success': False, 'message': 'Commande introuvable.'}), 404
        return jsonify({'success': True, 'order': order})

    def api_list_orders(self):
        establishment_id = request.args.get('establishment_id') or None
        return jsonify({'success': True, 'orders': self.adapter.list_orders(establishment_id)})

    def api_update_order_status(self, order_id):
        data = request.get_json(silent=True) or request.form.to_dict()
        new_status = data.get('status')
        if not new_status:
            return jsonify({'success': False, 'message': 'Statut requis.'}), 400
        try:
            order = self.adapter.update_order_status(
                order_id,
                new_status,
                actor_name=data.get('actor_name') or session.get('pseudo') or 'system',
                actor_role=data.get('actor_role') or 'staff',
                reason=data.get('reason'),
            )
            return jsonify({'success': True, 'order': order})
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)}), 400

    # ---------- Delivery / Y-Transit ----------
    def api_create_delivery_mission(self, order_id):
        order = self.adapter.get_order(order_id)
        if not order:
            return jsonify({'success': False, 'message': 'Commande introuvable.'}), 404
        if order['reception_mode'] != 'delivery':
            return jsonify({'success': False, 'message': "Cette commande n'est pas en mode livraison."}), 400
        est = self.adapter.get_establishment(order['establishment_id'])
        pickup_address = ", ".join([x for x in [(est or {}).get('address'), (est or {}).get('city')] if x])
        dropoff_address = order.get('customer_address') or ''
        payload = {
            'order_id': order['id'],
            'establishment_id': order['establishment_id'],
            'pickup': {'name': (est or {}).get('name'), 'address': pickup_address, 'phone': (est or {}).get('phone')},
            'dropoff': {'name': order.get('customer_name'), 'address': dropoff_address, 'phone': order.get('customer_phone')},
            'package': {'items_count': len(order.get('lines', [])), 'notes': order.get('notes')},
            'amount_to_collect': None,
        }
        mission = self.adapter.create_delivery_mission(order['id'], pickup_address, dropoff_address, payload)
        # mark order as handoff_to_transit if possible
        try:
            if order['status'] == 'preparation_completed':
                self.adapter.update_order_status(order['id'], 'handoff_to_transit', actor_name='system', actor_role='integration', reason='Mission transmise à Y-Transit')
        except Exception:
            pass
        return jsonify({'success': True, 'mission': mission, 'message': 'Demande de livraison créée (en attente de prise en charge Y-Transit).'})

    def api_delivery_webhook(self):
        data = request.get_json(silent=True) or {}
        key = data.get('idempotency_key') or (f"yfood-order-{data.get('order_id')}" if data.get('order_id') else None)
        status = data.get('status')
        if not key or not status:
            return jsonify({'success': False, 'message': 'idempotency_key/order_id et status requis.'}), 400
        mission = self.adapter.update_delivery_mission_status(key, status, event=data, external_mission_id=data.get('external_mission_id'))
        if not mission:
            return jsonify({'success': False, 'message': 'Mission introuvable.'}), 404
        # map some statuses to order status
        status_map = {
            'picked_up': 'delivering',
            'in_transit': 'delivering',
            'delivered': 'delivered',
            'delivery_failed': 'incident',
            'cancelled': 'cancelled',
        }
        mapped = status_map.get(status)
        if mapped:
            try:
                self.adapter.update_order_status(mission['order_id'], mapped, actor_name='y-transit', actor_role='delivery', reason=f'Webhook Y-Transit: {status}')
            except Exception:
                pass
        return jsonify({'success': True, 'mission': mission})

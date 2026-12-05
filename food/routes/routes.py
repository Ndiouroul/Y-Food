from flask import (Blueprint, render_template, session, redirect, url_for,
                   request, jsonify, send_from_directory)
import os

from tools.decorateurs.active_session import login_required
from domaine.ports_food.controller_port import PortControllerSignup
from domaine.ports_food.controller_port import PortControllerLogin


route_blueprint = Blueprint('main', __name__)
login_blueprint = Blueprint("login", __name__)

storage_path = os.getenv('STORAGE_PATH')


# --- ACCUEIL & AUTHENTIFICATION ---


@route_blueprint.route('/', methods=['GET'])
def index():
    return render_template('index.html')


@route_blueprint.route('/login', methods=['GET'])
def login():
    return render_template('login.html')


@route_blueprint.route('/dashboard', methods=['GET'])
@login_required
def dashboard():
    return render_template('dashboard/dashboard-index.html')


@route_blueprint.route('/inscription', methods=['GET'])
@route_blueprint.route('/register', methods=['GET'])
@route_blueprint.route('/signup', methods=['GET'])
def signup():
    return render_template('signup.html')


@route_blueprint.route('/connexion', methods=['GET'])
def connexion():
    return render_template('login.html')


@route_blueprint.route('/send-link-recovery', methods=['GET'])
def send_link_recovery():
    return render_template('password/send_recovery_link.html')


@route_blueprint.route('/logout')
def logout():
    session.clear()
    response = redirect(url_for('main.login'))
    response.delete_cookie('session')
    return response


@route_blueprint.route('/app/storage/<folder>/<filename>')
def serve_storage_file(folder, filename):
    storage_path = os.getenv('STORAGE_PATH')
    full_path = os.path.join(storage_path, folder)
    return send_from_directory(full_path, filename)


# --- ROUTES D'INSCRIPTION EN 2 ÉTAPES + RÉCUPÉRATION MOT DE PASSE ---

def register_auth_routes():
    from handler.wrappers.build_auth_account_service import init_auth_account_controller
    _state = {"ctrl": None}

    def ctrl():
        if _state["ctrl"] is None:
            _state["ctrl"] = init_auth_account_controller()
        return _state["ctrl"]

    @route_blueprint.route("/inscription/submit", methods=["POST"])
    def inscription_submit():
        return ctrl().request_signup()

    @route_blueprint.route("/inscription/confirmer/<token>", methods=["GET"])
    def signup_confirm(token):
        return ctrl().confirm_signup(token)

    @route_blueprint.route("/inscription/completer", methods=["GET"])
    def signup_complete_page():
        token = request.args.get("token", "")
        return ctrl().signup_complete_page(token)

    @route_blueprint.route("/inscription/completer/submit", methods=["POST"])
    def signup_complete_submit():
        return ctrl().complete_signup_submit()

    @route_blueprint.route("/password/send-link", methods=["POST"])
    def password_send_link():
        return ctrl().request_password_reset()

    @route_blueprint.route("/mot-de-passe/reinitialiser/<token>", methods=["GET"])
    def reset_password_page(token):
        return ctrl().reset_password_page(token)

    @route_blueprint.route("/mot-de-passe/reinitialiser/submit", methods=["POST"])
    def reset_password_submit():
        return ctrl().reset_password_submit()



# --- Y-FOOD CORE (établissements, catalogue, commandes, livraison) ---

def register_yfood_routes():
    from handler.wrappers.build_yfood_service import init_yfood_controller
    _state = {"ctrl": None}

    def ctrl():
        if _state["ctrl"] is None:
            _state["ctrl"] = init_yfood_controller()
        return _state["ctrl"]

    # Pages
    @route_blueprint.route('/etablissements', methods=['GET'])
    def yfood_establishments_page():
        return ctrl().establishments_page()

    @route_blueprint.route('/e/<slug>', methods=['GET'])
    def yfood_establishment_public_page(slug):
        return ctrl().establishment_public_page(slug)

    @route_blueprint.route('/commandes', methods=['GET'])
    def yfood_orders_page():
        return ctrl().orders_page()

    # API établissements
    @route_blueprint.route('/api/yfood/establishments', methods=['GET'])
    def api_yfood_list_establishments():
        return ctrl().api_list_establishments()

    @route_blueprint.route('/api/yfood/establishments', methods=['POST'])
    def api_yfood_create_establishment():
        return ctrl().api_create_establishment()

    # API articles / catalogue
    @route_blueprint.route('/api/yfood/establishments/<string:establishment_id>/items', methods=['GET'])
    def api_yfood_list_items(establishment_id):
        return ctrl().api_list_food_items(establishment_id)

    @route_blueprint.route('/api/yfood/establishments/<string:establishment_id>/items', methods=['POST'])
    def api_yfood_create_item(establishment_id):
        return ctrl().api_create_food_item(establishment_id)

    @route_blueprint.route('/api/yfood/items/<string:item_id>/availability', methods=['POST'])
    def api_yfood_item_availability(item_id):
        return ctrl().api_update_item_availability(item_id)

    # API menus du jour
    @route_blueprint.route('/api/yfood/establishments/<string:establishment_id>/menus', methods=['GET'])
    def api_yfood_list_menus(establishment_id):
        return ctrl().api_list_menus(establishment_id)

    @route_blueprint.route('/api/yfood/establishments/<string:establishment_id>/menus', methods=['POST'])
    def api_yfood_create_menu(establishment_id):
        return ctrl().api_create_menu_day(establishment_id)

    @route_blueprint.route('/api/yfood/menus/<int:menu_id>/items', methods=['POST'])
    def api_yfood_add_menu_item(menu_id):
        return ctrl().api_add_menu_item(menu_id)

    # API commandes
    @route_blueprint.route('/api/yfood/orders', methods=['GET'])
    def api_yfood_list_orders():
        return ctrl().api_list_orders()

    @route_blueprint.route('/api/yfood/orders', methods=['POST'])
    def api_yfood_create_order():
        return ctrl().api_create_order()

    @route_blueprint.route('/api/yfood/orders/<string:order_id>', methods=['GET'])
    def api_yfood_get_order(order_id):
        return ctrl().api_get_order(order_id)

    @route_blueprint.route('/api/yfood/orders/<string:order_id>/status', methods=['POST'])
    def api_yfood_update_order_status(order_id):
        return ctrl().api_update_order_status(order_id)

    # API livraison / Y-Transit
    @route_blueprint.route('/api/yfood/orders/<string:order_id>/delivery-mission', methods=['POST'])
    def api_yfood_create_delivery(order_id):
        return ctrl().api_create_delivery_mission(order_id)

    @route_blueprint.route('/api/yfood/delivery/webhook', methods=['POST'])
    def api_yfood_delivery_webhook():
        return ctrl().api_delivery_webhook()


# --- Compat / anciens helpers ---

def create_signup_routes(controller: PortControllerSignup):
    # Conservé pour compatibilité, mais le flux principal utilise register_auth_routes
    @route_blueprint.route("/inscription/submit-legacy", methods=["POST"])
    def converse_new_data():
        dto = request.form
        return controller.signup_submit(dto)
    return route_blueprint


def register_login_routes():
    from handler.wrappers.build_login_service import init_login_service
    _state = {"ctrl": None}

    def ctrl():
        if _state["ctrl"] is None:
            _state["ctrl"] = init_login_service()
        return _state["ctrl"]

    @route_blueprint.route("/connexion/submit", methods=["POST"])
    def login_submit():
        return ctrl().submit()


def create_login_routes(controller: PortControllerLogin):
    @route_blueprint.route("/connexion/submit-legacy", methods=["POST"])
    def login_submit_legacy():
        return controller.submit()
    return route_blueprint

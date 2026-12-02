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


def create_signup_routes(controller: PortControllerSignup):
    @route_blueprint.route("/inscription/submit", methods=["POST"])
    def converse_new_data():
        print("route inscription submit atteint")
        dto = request.form
        return controller.signup_submit(dto)
    return route_blueprint


def create_login_routes(controller: PortControllerLogin):
    @route_blueprint.route("/connexion/submit", methods=["POST"])
    def converse_new_data():
        dto = request.form
        return controller.login_submit(dto)
    return route_blueprint

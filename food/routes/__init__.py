from routes.routes import route_blueprint, register_login_routes, register_auth_routes, register_yfood_routes


def init_routes(app):
    """
    Enregistre le blueprint et branche les contrôleurs.
    """
    register_auth_routes()
    register_login_routes()
    register_yfood_routes()
    app.register_blueprint(route_blueprint)

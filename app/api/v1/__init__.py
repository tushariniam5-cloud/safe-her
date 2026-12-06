from flask import Blueprint

from app.api.v1 import routes

api_v1 = Blueprint("api_v1", __name__)
api_v1.register_blueprint(routes.blueprint)

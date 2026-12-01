from application.use_cases_food.signup import SignupService
from exceptions.exceptions import DomainException
from flask import jsonify, request
from domaine.dtos.admin_dto import AdminDTO
from domaine.ports_food.controller_port import PortControllerSignup


class SignupController(PortControllerSignup):
    def __init__(self, service_signup):
        self.service_signup = service_signup


    def signup_submit(self, dto):
        f = request.form
        champs = ('nom', 'prenom', 'email', 'pseudo', 'pwd1', 'pwd2')
        missing = [element for element in champs if not f.get(element)]
        if missing:
            return jsonify({
                'success': False,
                # 'message': f"Ces champs sont obligatoires: {', '.join(missing)}"
                'message': "Veuillez renseigner tous les champs obligatoires."
            })

        odt_owner = AdminDTO(
            nom=f['nom'],
            prenom=f['prenom'],
            email=f['email'],
            pseudo=f['pseudo'],
            pwd1=f['pwd1'],
            pwd2=f['pwd2'],
            role="admin",
        )

        try:
            res = self.service_signup.submit(odt_owner)
            if res:
                return jsonify({
                    'success': True,
                    'message': 'Inscription effectuee avec success !'
                })
        except DomainException as e:
            return jsonify({
                'success': False,
                'message': f"{str(e)}"
            })
        except Exception as e:
            raise DomainException(f"Erreur : {e}")
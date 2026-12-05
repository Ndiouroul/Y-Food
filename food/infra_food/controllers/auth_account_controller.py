from flask import jsonify, request, render_template, redirect, url_for
from exceptions.exceptions import DomainException


class AuthAccountController:
    def __init__(self, service):
        self.service = service

    # --- Signup step 1 ---
    def request_signup(self):
        f = request.form
        email = (f.get('email') or '').strip()
        pseudo = (f.get('pseudo') or '').strip()
        if not email or not pseudo:
            return jsonify({
                'success': False,
                'message': "Veuillez renseigner votre email et votre pseudo."
            })
        try:
            base_url = request.url_root.rstrip('/')
            self.service.request_signup(email=email, pseudo=pseudo, base_url=base_url)
            return jsonify({
                'success': True,
                'message': "Un lien de confirmation vous a été envoyé par email. Cliquez dessus pour continuer votre inscription."
            })
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)})
        except Exception as e:
            return jsonify({'success': False, 'message': f"Erreur lors de l'envoi du lien : {e}"})

    # --- Signup step 2: click email link ---
    def confirm_signup(self, token):
        try:
            data = self.service.confirm_signup(token)
            return redirect(url_for('main.signup_complete_page', token=data['token']))
        except DomainException as e:
            return render_template('password/token_error.html', title="Lien invalide", message=str(e)), 400
        except Exception:
            return render_template('password/token_error.html', title="Lien invalide", message="Lien de confirmation invalide ou expiré."), 400

    def signup_complete_page(self, token):
        # show completion form; token must be verified and unused
        try:
            row = self.service.token_adapter.get_verified_unused_token(token, 'signup')
            if not row:
                raw = self.service.token_adapter.get_valid_token(token, 'signup')
                if raw and raw.get('verified_at') is None:
                    # not verified yet, verify it now (supports direct open)
                    data = self.service.confirm_signup(token)
                    row = self.service.token_adapter.get_verified_unused_token(token, 'signup')
                if not row:
                    return render_template('password/token_error.html', title="Lien invalide", message="Lien d'inscription invalide ou expiré."), 400
            return render_template('signup_complete.html', token=token, email=row.get('email'), pseudo=row.get('pseudo'))
        except DomainException as e:
            return render_template('password/token_error.html', title="Lien invalide", message=str(e)), 400

    def complete_signup_submit(self):
        f = request.form
        token = (f.get('token') or '').strip()
        nom = (f.get('nom') or '').strip()
        prenom = (f.get('prenom') or '').strip()
        pwd1 = f.get('pwd1') or ''
        pwd2 = f.get('pwd2') or ''

        missing = [k for k, v in {'nom': nom, 'prenom': prenom, 'pwd1': pwd1, 'pwd2': pwd2}.items() if not v]
        if not token:
            return jsonify({'success': False, 'message': "Jeton de confirmation manquant. Veuillez reprendre le lien reçu par email."})
        if missing:
            return jsonify({'success': False, 'message': "Veuillez renseigner tous les champs obligatoires."})

        try:
            self.service.complete_signup(token=token, nom=nom, prenom=prenom, pwd1=pwd1, pwd2=pwd2)
            return jsonify({'success': True, 'message': "Inscription finalisée avec succès ! Vous pouvez maintenant vous connecter."})
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)})
        except Exception as e:
            return jsonify({'success': False, 'message': f"Erreur lors de l'inscription : {e}"})

    # --- Password reset ---
    def request_password_reset(self):
        f = request.form
        email = (f.get('email') or '').strip()
        if not email:
            return jsonify({'success': False, 'message': "Veuillez renseigner votre adresse email."})
        try:
            base_url = request.url_root.rstrip('/')
            self.service.request_password_reset(email=email, base_url=base_url)
            return jsonify({
                'success': True,
                'message': "Si un compte est associé à cet email, un lien de réinitialisation vous a été envoyé."
            })
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)})
        except Exception as e:
            return jsonify({'success': False, 'message': f"Erreur lors de l'envoi du lien : {e}"})

    def reset_password_page(self, token):
        try:
            data = self.service.verify_reset_token(token)
            return render_template('password/reset_password.html', token=token, email=data.get('email'))
        except DomainException as e:
            return render_template('password/token_error.html', title="Lien invalide", message=str(e)), 400

    def reset_password_submit(self):
        f = request.form
        token = (f.get('token') or '').strip()
        pwd1 = f.get('pwd1') or ''
        pwd2 = f.get('pwd2') or ''
        if not token:
            return jsonify({'success': False, 'message': "Jeton manquant. Veuillez reprendre le lien reçu par email."})
        try:
            self.service.reset_password(token=token, pwd1=pwd1, pwd2=pwd2)
            return jsonify({'success': True, 'message': "Mot de passe réinitialisé avec succès. Vous pouvez vous connecter."})
        except DomainException as e:
            return jsonify({'success': False, 'message': str(e)})
        except Exception as e:
            return jsonify({'success': False, 'message': f"Erreur lors de la réinitialisation : {e}"})

import click

from .db import Session


def register_cli(app):
    @app.cli.group("yfood")
    def group():
        """Commandes d'exploitation Y-Food."""

    @group.command("tick")
    def tick_cmd():
        """Exécute une fois les tâches planifiées."""
        from .services.jobs import tick
        click.echo(tick())

    @group.command("seed")
    def seed_cmd():
        """Crée des établissements de démonstration (jamais en production)."""
        if app.config.get("ENV") == "production":
            raise click.ClickException("Interdit en production.")
        from .seed import seed_demo
        click.echo(seed_demo())
        Session.commit()

    @group.command("grant-role")
    @click.argument("email")
    @click.argument("role")
    def grant_role(email, role):
        """Attribue un rôle de plateforme à un compte existant (administration, modération, comptabilité, support)."""
        from .models import RoleAssignment
        from .services import access, identity
        if role not in access.ROLES:
            raise click.ClickException(f"Rôle inconnu : {', '.join(access.ROLES)}")
        user = identity.user_by_login(email)
        if not user:
            raise click.ClickException("Compte introuvable.")
        Session.add(RoleAssignment(user_id=user.id, role=role, scope_type="global", scope_id=None))
        Session.commit()
        click.echo(f"Rôle {role} attribué.")

    @group.command("relay")
    def relay_cmd():
        """Publie une fois les événements de l'outbox vers Redpanda (si KAFKA_BROKERS est défini)."""
        from .services import relay
        click.echo(relay.publish_pending())
        Session.commit()

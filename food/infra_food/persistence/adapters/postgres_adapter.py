from domaine.ports_food.postgres_port import PortLogin
from domaine.ports_food.postgres_port import PortPostgresSignup
from exceptions.exceptions import DomainException


class AdapterLogin(PortLogin):
    def __init__(self, conn, executor):
        self.conn = conn
        self.executor = executor

    def login(self, pseudo):
        query = " SELECT * FROM users WHERE pseudo = %s "

        params = (pseudo,)

        try:
            res = self.executor.fetch_one(query, params, self.conn)
            return res

        except Exception as e:
            print(f"Error login : {e}")
            raise DomainException(f"Erreur connexion : {e}")


class AdapterSignupPostgres(PortPostgresSignup):
    def __init__(self, conn, executor):
        self.conn = conn
        self.executor = executor

    def signup(self, doc):
        query = ("INSERT INTO users (pseudo, user_matricule, password, email, user_role)"
                 "VALUES(%s, %s, %s, %s, %s)")
        params = (doc['pseudo'], doc['matricule'], doc['pwd'], doc['email'], doc['role'])

        try:
            res = self.executor.fetch(query, params, self.conn)
            return res
        except Exception as e:
            print(f"Erreor signup : {e}")
            raise DomainException(f"Erreur inscription PG : {e}")


    def check_admin(self, email, pseudo):
        query = "SELECT * from users WHERE pseudo = %s OR email = %s"
        params = (pseudo, email)
        try:
            res = self.executor.fetch_one(query, params, self.conn)
            return res
        except Exception as e:
            print(f"Erreur : {e}")
            raise DomainException(f"Erreur checking user : {e}")
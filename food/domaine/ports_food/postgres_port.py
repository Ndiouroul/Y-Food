from abc import ABC, abstractmethod



class PortLogin(ABC):
    @abstractmethod
    def login(self, doc):
        pass

class PortPostgresSignup(ABC):
    @abstractmethod
    def signup(self, doc):
        pass

    @abstractmethod
    def check_admin(self, email, pseudo):
        pass

    @abstractmethod
    def get_by_email(self, email):
        pass

    @abstractmethod
    def update_password_by_email(self, email, hashed_password):
        pass
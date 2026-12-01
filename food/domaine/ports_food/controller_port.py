from abc import ABC, abstractmethod

class PortControllerSignup(ABC):
    @abstractmethod
    def signup_submit(self, dto):
        print("port singup atteint !!!")
        pass

class PortControllerLogin(ABC):
    @abstractmethod
    def login_submit(self, dto):
        pass

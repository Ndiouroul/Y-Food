from abc import ABC, abstractmethod

class PortsBuildDependencies(ABC):
    @abstractmethod
    def init_signup_service(self):
        pass
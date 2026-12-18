"""Условный драйвер для демонстрации офлайн-анализа."""

from extronlib.interface import EthernetClientInterface


class EthernetClass(EthernetClientInterface):
    def __init__(self, host, port, Protocol='TCP', Model=None):
        super().__init__(host, port, Protocol=Protocol)
        self.Models = ['Demo Display 100', 'Demo Display 110']
        self.Model = Model

    def Set(self, command, value, qualifier=None):
        """Демонстрационный метод драйвера."""

    def Update(self, command, qualifier=None):
        """Демонстрационный запрос статуса."""

    def UpdatePower(self, value=None, qualifier=None):
        """Пример опроса питания экрана."""

    def UpdateInput(self, value=None, qualifier=None):
        """Пример запроса активного видеовхода."""

    def ReadStatus(self, command, qualifier=None):
        """Демонстрационное чтение состояния без подключения к оборудованию."""

    def SubscribeStatus(self, command, qualifier, callback):
        """Пример регистрации обработчика статуса для статического анализа."""

import flame_config as config
from wifi_setup import SetupPortal as WifiSetupPortal


class SetupPortal(WifiSetupPortal):
    def __init__(self, ap, save_config):
        super().__init__(ap, save_config, config, "불꽃 감지 센서")

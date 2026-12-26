import configparser
from pathlib import Path
import unittest


class MinecraftServiceConfigurationTests(unittest.TestCase):
    def test_network_address_families_include_netlink(self):
        service = Path(__file__).resolve().parents[1] / "systemd" / "minecraft.service"
        source = service.read_text(encoding="utf-8")
        declarations = [
            line for line in source.splitlines()
            if line.strip().startswith("RestrictAddressFamilies=")
        ]
        self.assertEqual(len(declarations), 1)

        config = configparser.ConfigParser(interpolation=None, strict=False)
        config.read_string(source)

        families = set(config.get("Service", "RestrictAddressFamilies").split())
        self.assertEqual(families, {"AF_UNIX", "AF_INET", "AF_INET6", "AF_NETLINK"})


if __name__ == "__main__":
    unittest.main()

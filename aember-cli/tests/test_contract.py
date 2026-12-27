import unittest
from pathlib import Path

from aember import contract
from aember.manifest import parse


def manifest(**kw):
    data = {"name": "app", "rootfs": {"dir": "s"}, "command": ["/app"]}
    data.update(kw)
    return parse(data, Path("/p"))


def conf(**kw) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in contract.lxc_config(manifest(**kw)).splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = (x.strip() for x in line.split("=", 1))
            out.setdefault(k, []).append(v)
    return out


class LxcConfigTest(unittest.TestCase):
    def test_no_new_privileges(self):
        from aember.contract import lxc_config
        from aember.manifest import parse

        data = {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"]}
        conf = lxc_config(parse(data, Path("/p")))
        self.assertIn("lxc.no_new_privs = 1", conf)
        # aember's LXC is built without libcap: it can't parse cap names.
        self.assertNotIn("lxc.cap.drop", conf)

    def test_seccomp_profile_unless_switched_off(self):
        from aember.contract import SECCOMP_PROFILE, lxc_config
        from aember.manifest import ManifestError, parse

        data = {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"]}
        line = f"lxc.seccomp.profile = {SECCOMP_PROFILE}"
        self.assertIn(line, lxc_config(parse(data, Path("/p"))))
        off = lxc_config(parse({**data, "seccomp": False}, Path("/p")))
        self.assertNotIn("lxc.seccomp", off)
        with self.assertRaises(ManifestError):
            parse({**data, "seccomp": "yes"}, Path("/p"))

    def test_host_dirs_go_into_config_json_only_when_given(self):
        from aember.contract import config_json
        from aember.manifest import parse

        base = {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"]}
        m = parse(base, Path("/p"))
        self.assertNotIn("host_dirs", config_json(m, ["/a"]))
        m = parse({**base, "host_dirs": ["/run/a"]}, Path("/p"))
        self.assertEqual(config_json(m, ["/a"])["host_dirs"], ["/run/a"])

    def test_the_rootfs_is_where_containerd_mounts_the_overlay(self):
        c = conf()
        self.assertEqual(c["lxc.rootfs.path"], ["dir:/var/lib/aember/containers/app"])
        self.assertEqual(c["lxc.uts.name"], ["app"])
        self.assertEqual(c["lxc.mount.auto"], ["proc:mixed sys:mixed"])
        self.assertEqual(c["lxc.autodev"], ["1"])

    def test_console_output_goes_to_a_rotating_log(self):
        c = conf()
        self.assertEqual(
            c["lxc.console.logfile"], ["/var/log/aember-container-app.log"]
        )
        self.assertEqual(c["lxc.console.rotate"], ["1"])
        self.assertNotIn("lxc.console.logfile", conf(console_log=False))

    def test_networks(self):
        self.assertEqual(conf()["lxc.net.0.type"], ["none"])  # host
        self.assertEqual(conf(network="isolated")["lxc.net.0.type"], ["empty"])
        c = conf(
            network={
                "bridge": "lxcbr0",
                "address": "10.0.3.9/24",
                "gateway": "10.0.3.1",
            }
        )
        self.assertEqual(c["lxc.net.0.type"], ["veth"])
        self.assertEqual(c["lxc.net.0.link"], ["lxcbr0"])
        self.assertEqual(c["lxc.net.0.ipv4.address"], ["10.0.3.9/24"])
        self.assertEqual(c["lxc.net.0.ipv4.gateway"], ["10.0.3.1"])

    def test_env_workdir_devices_and_raw_lines(self):
        c = conf(
            env={"B": "2", "A": "1"},
            workdir="/srv",
            devices=["/dev/fb0", "/dev/dri"],
            device_allow=["c 29:0 rwm"],
            lxc=["lxc.cap.drop = sys_module"],
        )
        self.assertEqual(c["lxc.environment"], ["A=1", "B=2"])
        self.assertEqual(c["lxc.init.cwd"], ["/srv"])
        # Regression: any allow rule makes an allow-list; with only fb0's rule
        # the init couldn't open /dev/null and exited 1 (aember-monitor). The
        # basics come first.
        self.assertEqual(
            c["lxc.cgroup2.devices.allow"],
            [*contract.BASE_DEVICE_ALLOW, "c 29:0 rwm"],
        )
        self.assertIn("c 1:3 rwm", contract.BASE_DEVICE_ALLOW)  # /dev/null
        self.assertIn(
            "/dev/fb0 dev/fb0 none bind,create=file,optional 0 0", c["lxc.mount.entry"]
        )
        self.assertIn(
            "/dev/dri dev/dri none bind,create=dir,optional 0 0", c["lxc.mount.entry"]
        )
        self.assertEqual(c["lxc.cap.drop"], ["sys_module"])

    def test_devices_without_allow_rules_add_no_device_filter(self):
        c = conf(devices=["/dev/fb0"])
        self.assertNotIn("lxc.cgroup2.devices.allow", c)


class EntryTest(unittest.TestCase):
    def test_config_json_is_how_containerd_starts_it(self):
        c = contract.config_json(manifest(restart_policy="on-failure"), ["/app", "-v"])
        self.assertEqual(c["name"], "app")
        self.assertEqual(c["command"], ["/app", "-v"])
        self.assertEqual(c["restart_policy"], "on-failure")
        for key in ("init", "stop_timeout", "max_restart_attempts", "restart_delay"):
            self.assertIn(key, c)
        self.assertNotIn("dependencies", c)  # the board's containers.json

    def test_entry_is_the_name_and_what_it_needs(self):
        self.assertEqual(contract.containers_entry(manifest()), {"name": "app"})
        self.assertEqual(
            contract.containers_entry(manifest(dependencies=["db"])),
            {"name": "app", "dependencies": ["db"]},
        )
        self.assertEqual(contract.package_name("app"), "app.aember")


if __name__ == "__main__":
    unittest.main()

    def test_entry_names_the_services_it_needs(self):
        self.assertEqual(
            contract.containers_entry(manifest(services=["aember-netd"])),
            {"name": "app", "services": ["aember-netd"]},
        )

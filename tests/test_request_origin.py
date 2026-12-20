"""Cross-site and DNS-rebinding requests are refused (app/request_origin.py),
and the ways the owner really reaches the app still work: direct loopback,
Pinokio's *.localhost proxy, LAN IPs, Docker, and clients with no Origin."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

from request_origin import get_request_refusal, is_allowed_host  # noqa: E402

CORS = ["http://127.0.0.1:4200", "http://localhost:4200"]


def refusal(method="POST", host="127.0.0.1:4200", origin=None, referer=None,
            origins=CORS, hosts=()):
    result = get_request_refusal(method, host, origin, referer, origins, hosts)
    return result[0] if result else None


class HostTests(unittest.TestCase):
    def test_rebinding_hostnames_are_refused_on_every_method(self):
        for host in ("evil.example", "evil.example:4200", "localhost.evil.com",
                     "evil.localhost.example.com", "", None, "[bad"):
            for method in ("GET", "POST"):
                self.assertEqual("host", refusal(method, host), (host, method))

    def test_ip_localhost_and_dotless_hosts_are_allowed(self):
        for host in ("127.0.0.1:4200", "10.0.0.12:42000", "[::1]:4200", "203.0.113.9",
                     "localhost:4200", "4200.localhost", "LOCALHOST", "testserver", "mybox:4200"):
            self.assertTrue(is_allowed_host(host), host)

    def test_a_configured_hostname_is_allowed(self):
        self.assertFalse(is_allowed_host("box.lan:4200"))
        self.assertTrue(is_allowed_host("box.lan:4200", [" Box.LAN "]))


class OriginTests(unittest.TestCase):
    def test_cross_site_unsafe_requests_are_refused(self):
        for origin in ("http://evil.example", "https://attacker.example", "null", "NULL",
                       "http://1.2.3.4", "http://evil.localhost.example.com",
                       "http://localhost.evil.com", "ftp://127.0.0.1", "garbage"):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                self.assertEqual("origin", refusal(method, origin=origin), (origin, method))

    def test_a_cross_site_referer_alone_is_refused(self):
        self.assertEqual("origin", refusal(referer="http://evil.example/page?x=1"))
        self.assertEqual("origin", refusal(referer="not a url"))

    def test_safe_methods_are_not_origin_checked(self):
        for method in ("GET", "HEAD", "OPTIONS"):
            self.assertIsNone(refusal(method, origin="http://evil.example"))

    def test_same_origin_and_local_sources_are_allowed(self):
        cases = [("127.0.0.1:4200", "http://127.0.0.1:4200"),
                 ("127.0.0.1:4200", "https://4200.localhost"),        # Pinokio proxy, Host rewritten
                 ("4200.localhost", "https://4200.localhost"),        # Pinokio proxy, Host passed through
                 ("10.0.0.12:42000", "http://10.0.0.12:42000"),       # LAN access
                 ("127.0.0.1:9999", "http://localhost:4200"),         # the CORS fixture's shape
                 ("box", "http://box"),                               # same origin, default port
                 ("box:443", "https://box"),
                 ("192.168.1.5:4200", "http://192.168.1.5:4200")]
        for host, origin in cases:
            self.assertIsNone(refusal(host=host, origin=origin), (host, origin))

    def test_a_same_name_on_another_port_is_not_same_origin(self):
        self.assertEqual("origin", refusal(host="box:4200", origin="http://box:8080"))

    def test_a_local_referer_is_allowed_and_no_origin_or_referer_is_a_non_browser_client(self):
        self.assertIsNone(refusal(referer="http://127.0.0.1:4200/static/index.html"))
        self.assertIsNone(refusal(origin=None, referer=None))
        self.assertIsNone(refusal(origin="  ", referer=None))

    def test_configured_origins_are_allowed(self):
        self.assertEqual("origin", refusal(origin="https://audio.example.com"))
        self.assertIsNone(refusal(origin="https://audio.example.com",
                                  origins=CORS + ["https://audio.example.com"]))


if __name__ == "__main__":
    unittest.main()

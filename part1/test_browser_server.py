"""Local HTTP startup must keep the browser on permitted loopback ports."""
import unittest
from contextlib import redirect_stderr
from http.client import HTTPConnection
from io import StringIO
from threading import Thread
from socket import create_connection
from unittest.mock import patch, sentinel

from stand import StandRequestHandler, StandServer, browser_server


class BrowserServerTests(unittest.TestCase):
    @patch("stand.secrets.randbelow", side_effect=[0, 16383])
    @patch("stand.make_server", side_effect=[OSError("port reserved"), sentinel.server])
    def test_retry_binds_the_actual_server_in_private_range(self, make, rnd):
        self.assertIs(browser_server(sentinel.app), sentinel.server)
        self.assertEqual([c.args for c in make.call_args_list],
                         [("127.0.0.1",49152,sentinel.app),("127.0.0.1",65535,sentinel.app)])
        self.assertTrue(all(c.kwargs == {"server_class":StandServer,"handler_class":StandRequestHandler} for c in make.call_args_list))

    @patch("stand.secrets.randbelow", return_value=0)
    @patch("stand.make_server", side_effect=OSError("port reserved"))
    def test_retry_is_bounded(self, make, rnd):
        with self.assertRaisesRegex(RuntimeError, "No browser-safe"):
            browser_server(sentinel.app)
        self.assertEqual(make.call_count,24)

class SafeLocalAccessLog(unittest.TestCase):
    def test_request_path_and_query_never_enter_access_log(self):
        def app(environ,start_response):
            start_response("200 OK",[("Content-Type","text/plain"),("Content-Length","2")])
            return [b"ok"]
        output=StringIO()
        with browser_server(app) as server,redirect_stderr(output):
            worker=Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                conn.request("GET","/api/synthetic-org/part1/queue?q=synthetic-contact-marker")
                response=conn.getresponse()
                self.assertEqual(response.status,200)
                response.read();conn.close()
            finally:
                server.shutdown();worker.join(timeout=5)
        self.assertNotIn("synthetic-contact-marker",output.getvalue())
        self.assertNotIn("synthetic-org",output.getvalue())
        self.assertIn("GET workspace 200",output.getvalue())

    def test_malformed_and_wsgi_error_are_categorical(self):
        def app(environ,start_response):
            raise RuntimeError("synthetic-exception-marker")
        output=StringIO()
        with browser_server(app) as server,redirect_stderr(output):
            worker=Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                conn.request("GET","/part1/")
                response=conn.getresponse();self.assertEqual(response.status,500);response.read();conn.close()
                with create_connection(("127.0.0.1",server.server_port),timeout=5) as raw:
                    raw.sendall(b"GET /synthetic-invalid-marker HTTP/9.9\r\nHost: localhost\r\n\r\n")
                    raw.recv(4096)
            finally:
                server.shutdown();worker.join(timeout=5)
        text=output.getvalue()
        self.assertNotIn("synthetic-exception-marker",text)
        self.assertNotIn("synthetic-invalid-marker",text)
        self.assertIn("Local HTTP application error.",text)
        self.assertIn("Local HTTP request rejected.",text)

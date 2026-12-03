"""wizard-os#1231: the box owner opening Connected accounts from Wizard over the tailnet gets in without the owner
token (Tailscale Serve's one Tailscale-User-Login, like the switch endpoint and the other apps); agents, bearers,
box-local hosts, cross-site requests and other tailnet logins still do not. Real Handler, no broker needed."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

BOX = 'box.tail1231.ts.net'
OWNER = 'owner@example.invalid'


class TailnetOwnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'DATA_DIR': self.tmp.name, 'CONNECTORS_OWNER_TOKEN': 'o' * 40,
                                           'CONNECTORS_MCP_TOKEN': 'm' * 40, 'WIZARD_OWNER_LOGINS': OWNER})
        self.env.start()
        import server
        self.server = server
        self.saved = (server.HOSTS, server.ORIGINS, server.OWNER, server.google_status)
        server.HOSTS = server.HOSTS | {BOX}
        server.ORIGINS = {'https://' + BOX}
        server.OWNER = 'o' * 40
        server.google_status = lambda: {'state': 'unconfigured', 'accounts': [], 'grants': [], 'bindings': []}
        self.web = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d' % self.web.server_port

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()
        s = self.server
        s.HOSTS, s.ORIGINS, s.OWNER, s.google_status = self.saved
        self.env.stop()
        self.tmp.cleanup()

    def call(self, path, headers, data=None):
        h = {'Host': BOX, **headers}
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            h['Content-Type'] = 'application/json'
        try:
            with urlopen(Request(self.base + path, data=body, headers=h, method='POST' if body else 'GET')) as r:
                return r.status, json.loads(r.read() or b'null')
        except HTTPError as e:
            return e.code, json.loads(e.read() or b'null')

    def owner(self, **extra):
        return {'Tailscale-User-Login': OWNER, 'Sec-Fetch-Site': 'same-origin', **extra}

    def test_owner_opens_without_token(self):
        status, body = self.call('/api/state', self.owner())
        self.assertEqual(status, 200, body)
        self.assertIn('google', body)

    def test_owner_write_from_the_page(self):
        status, body = self.call('/api/session/logout', self.owner(Origin='https://' + BOX), {})
        self.assertEqual(status, 200, body)

    def test_no_login_still_asks_for_the_token(self):
        self.assertEqual(self.call('/api/state', {'Sec-Fetch-Site': 'same-origin'})[0], 401)

    def test_token_still_works(self):
        self.assertEqual(self.call('/api/state', {'Authorization': 'Bearer ' + 'o' * 40})[0], 200)

    def test_agents_never_get_owner_access(self):
        for extra in ({'X-Wizard-Agent': 'main'}, {'Authorization': 'Bearer ' + 'm' * 40}, {'X-Wizard-Grant': 'k'}):
            self.assertEqual(self.call('/api/state', self.owner(**extra))[0], 401, extra)
        agreements = {'agreements': ['x'], 'version': '1', 'country': 'US'}
        status, _ = self.call('/api/google/agreements', self.owner(Origin='https://' + BOX, **{'X-Wizard-Agent': 'main'}),
                              agreements)
        self.assertEqual(status, 401)

    def test_other_tailnet_login_refused(self):
        self.assertEqual(self.call('/api/state', self.owner(**{'Tailscale-User-Login': 'guest@example.invalid'}))[0], 401)

    def test_box_local_host_refused(self):
        self.assertEqual(self.call('/api/state', {**self.owner(), 'Host': 'localhost'})[0], 401)
        self.assertEqual(self.call('/api/state', {**self.owner(), 'Host': 'wizard-connectors-calendar:8799'})[0], 401)

    def test_cross_site_and_originless_write_refused(self):
        self.assertEqual(self.call('/api/state', self.owner(**{'Sec-Fetch-Site': 'cross-site'}))[0], 403)
        self.assertEqual(self.call('/api/session/logout', self.owner(), {})[0], 401)

    def test_any_login_when_owner_unknown(self):
        # Before the App Manager fills WIZARD_OWNER_LOGINS: the same rule as this app's switch endpoint.
        with patch.dict(os.environ, {'WIZARD_OWNER_LOGINS': ''}):
            self.assertEqual(self.call('/api/state', self.owner(**{'Tailscale-User-Login': 'x@example.invalid'}))[0], 200)

    def test_recipe_asks_the_app_manager_for_the_owner_login(self):
        compose = (Path(__file__).resolve().parents[1] / 'runtipi/docker-compose.yml').read_text()
        self.assertIn('WIZARD_OWNER_LOGINS: ${WIZARD_OWNER_LOGINS:-}', compose)


if __name__ == '__main__':
    unittest.main()

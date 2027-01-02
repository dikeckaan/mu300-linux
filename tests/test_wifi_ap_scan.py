"""SC2355 access-point scans while clients are associated.

The firmware acknowledges a scan requested on the access point's own interface, then keeps acknowledging the
associated clients' data without handing it to the host until they associate again (issue #616). The driver refuses
that scan while the AP has clients; hostapd's coexistence scan at startup (no clients yet) and station/P2P-device
scans still run. The 5.4 patch adds the same guard.
"""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

WLAN = TOP / 'upstream' / 'modules' / 'sprd_wlan_combo' / 'sc2355'
PATCH = TOP / 'kernel' / 'patches' / 'wlan_combo-ap-scan-clients.patch'


def function(text, name):
    m = re.search(r'(?m)^(?:static )?(?:inline )?(?:bool|int|void) ' + re.escape(name) + r'\(', text)
    if not m:
        raise AssertionError(f'{name} not found')
    return text[m.start():text.index('\n}', m.start()) + 2]


HARNESS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef uint8_t u8;
#define MAX_LUT_NUM 32
#define ETH_ALEN 6
#define READ_ONCE(x) (x)
enum { SPRD_MODE_NONE, SPRD_MODE_STATION, SPRD_MODE_AP, SPRD_MODE_P2P_DEVICE = 4, SPRD_MODE_P2P_CLIENT,
       SPRD_MODE_P2P_GO, SPRD_MODE_STATION_SECOND };
struct tx_address { uint8_t da[ETH_ALEN]; };
struct sprd_peer_entry { union { struct tx_address tx; }; uint8_t ctx_id; };
struct sprd_hif { struct sprd_peer_entry peer_entry[MAX_LUT_NUM]; };
struct sprd_priv { struct sprd_hif hif; };
struct net_device { uint8_t dev_addr[ETH_ALEN]; };
struct sprd_vif { struct sprd_priv *priv; struct net_device *ndev; uint8_t ctx_id; int mode; };
static bool is_valid_ether_addr(const uint8_t *a) {
    static const uint8_t zero[ETH_ALEN];
    return memcmp(a, zero, ETH_ALEN) && !(a[0] & 1);
}
static bool ether_addr_equal(const uint8_t *a, const uint8_t *b) { return !memcmp(a, b, ETH_ALEN); }
'''

CASES = r'''
static void reset(struct sprd_priv *priv, struct net_device *ndev, struct sprd_vif *vif, int mode) {
    memset(priv, 0, sizeof(*priv));
    memset(ndev, 0, sizeof(*ndev));
    ndev->dev_addr[0] = 0x02; ndev->dev_addr[5] = 0x01;
    *vif = (struct sprd_vif){ .priv = priv, .ndev = ndev, .ctx_id = 1, .mode = mode };
}
static void peer(struct sprd_priv *priv, int i, uint8_t last, uint8_t ctx) {
    priv->hif.peer_entry[i].tx.da[0] = 0x02;
    priv->hif.peer_entry[i].tx.da[5] = last;
    priv->hif.peer_entry[i].ctx_id = ctx;
}
int main(void) {
    struct sprd_priv priv; struct net_device ndev; struct sprd_vif vif;
    reset(&priv, &ndev, &vif, SPRD_MODE_AP);
    assert(!sc2355_scan_has_clients(&vif));                         /* no peers: hostapd's startup scan runs */
    peer(&priv, 0, 0x01, 1);                                        /* the AP's own address */
    assert(!sc2355_scan_has_clients(&vif));
    priv.hif.peer_entry[0].tx.da[0] = 0xff;                         /* broadcast */
    assert(!sc2355_scan_has_clients(&vif));
    peer(&priv, 1, 0x22, 2);                                        /* another interface's peer */
    assert(!sc2355_scan_has_clients(&vif));
    peer(&priv, 2, 0x33, 1);                                        /* an associated client */
    assert(sc2355_scan_has_clients(&vif));
    vif.mode = SPRD_MODE_STATION;
    assert(!sc2355_scan_has_clients(&vif));                         /* station scans still run */
    vif.mode = SPRD_MODE_P2P_DEVICE; vif.ndev = NULL;
    assert(!sc2355_scan_has_clients(&vif));
    vif.mode = SPRD_MODE_AP; vif.ndev = NULL;
    assert(!sc2355_scan_has_clients(&vif));                         /* a vif without netdev is never checked */
    vif.mode = SPRD_MODE_P2P_GO; vif.ndev = &ndev;
    assert(sc2355_scan_has_clients(&vif));                          /* a P2P group's clients count too */
    return 0;
}
'''


class ApScanClients(unittest.TestCase):
    def run_helper(self, helper):
        cc = shutil.which('cc')
        if not cc:
            self.skipTest('needs a host C compiler')
        with tempfile.TemporaryDirectory(prefix='mu300-ap-scan-') as tmp:
            src, exe = Path(tmp) / 'check.c', Path(tmp) / 'check'
            src.write_text(HARNESS + helper + CASES)
            p = subprocess.run([cc, '-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function', str(src), '-o', str(exe)],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_ap_scan_with_clients_is_refused(self):
        text = (WLAN / 'scan.c').read_text()
        helper = function(text, 'sc2355_scan_has_clients')
        body = function(text, 'sc2355_scan')
        self.assertIn('if (sc2355_scan_has_clients(vif)) {', body)
        for later in ('sprd_set_probereq_ie', 'scan_init_list(vif)', 'priv->scan_request = request;'):
            self.assertLess(body.index('sc2355_scan_has_clients(vif)'), body.index(later), later)
        guard = body[body.index('sc2355_scan_has_clients(vif)'):]
        self.assertIn('\t\treturn -EBUSY;', guard)
        self.run_helper(helper)

    def test_the_vendor_kernel_gets_the_same_guard(self):
        patch = PATCH.read_text()
        for line in ('+static bool sc2355_scan_has_clients(struct sprd_vif *vif)',
                     '+\tif (sc2355_scan_has_clients(vif)) {',
                     '+\t\treturn -EBUSY;'):
            self.assertIn(line, patch)
        added = '\n'.join(line[1:] for line in patch.splitlines()
                          if line.startswith('+') and not line.startswith('+++')) + '\n'
        self.run_helper(function(added, 'sc2355_scan_has_clients'))
        build = (TOP / 'kernel' / 'build-all.sh').read_text()
        self.assertIn("'wlan_combo-*.patch'", build)


if __name__ == '__main__':
    unittest.main()
